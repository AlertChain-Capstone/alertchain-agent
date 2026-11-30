# AlertChain sandbox backend deployment

On November 30, 2026, CloudFormation completed the first backend deployment in account `281466185607`, region `us-east-2`. Both stacks reached `CREATE_COMPLETE`.

| Deployment record | Value |
|---|---|
| Branch and source | `feature/aws-deployment-readiness` at `e401238d5a0768a5ae20c09f253141e3b7eb51e6`, clean working tree before deployment |
| Application stack ID | `arn:aws:cloudformation:us-east-2:281466185607:stack/alertchain-sandbox/9399d430-ecd4-11f1-bbc5-02394f73f601` |
| Reviewed change set | `arn:aws:cloudformation:us-east-2:281466185607:changeSet/samcli-deploy1796053316/d773b85a-efff-46b3-8039-3b6622433069` |
| SAM artifact stack ID | `arn:aws:cloudformation:us-east-2:281466185607:stack/aws-sam-cli-managed-default/74687260-ecd4-11f1-ac30-06fcdb7f7527` |
| API ID and stage | `d0495uwdyh`, `$default` |
| Health endpoint | `https://d0495uwdyh.execute-api.us-east-2.amazonaws.com/health` |
| Profile and STS identity | `alertchain`, `arn:aws:sts::281466185607:assumed-role/AccountFullAccessRole/34d81458-3091-702a-ad40-52ce0e718384` |

AWS CLI 2.40.3 verified STS against the official Ohio endpoint. The regional checks found no ownership or name conflicts. With configured endpoint overrides disabled, the deployment ran through `scripts/deploy.ps1 -StackName alertchain-sandbox -ExpectedAccountId 281466185607 -Region us-east-2`. SAM used the reviewed template defaults and requested change-set confirmation.

## Resources

The application change set contained 24 additions. Every addition matched the reviewed backend. There were zero modifications, removals, or replacements.

| Resource | Deployed names or count |
|---|---|
| DynamoDB tables | `alertchain-alerts`, `alertchain-investigations`, `alertchain-evidence`, `alertchain-incidents`, `alertchain-baselines` |
| Lambda, execution role, log group | `alertchain-backend`, `alertchain-sandbox-BackendExecutionRole-ESe4rYCw5yZk`, `/alertchain/backend` |
| HTTP API and stage | `d0495uwdyh`, `$default` |
| EventBridge rules | `alertchain-sandbox-GuardDutyFindingsRule-yMRijfPLgLIA`, `alertchain-sandbox-SelectedCloudTrailRule-4CFxyuJMdBaq` |
| Lambda invocation permissions | Ten for API Gateway routes and two for EventBridge rules |
| Separate SAM-managed resources | S3 bucket `aws-sam-cli-managed-default-samclisourcebucket-36eogzjqafvb` and its bucket policy |

## Live verification

API Gateway returned `AWS_IAM` for all ten route keys.

| Method | Paths |
|---|---|
| GET | `/health`, `/alerts`, `/alerts/{alertId}`, `/alerts/{alertId}/raw-event`, `/alerts/{alertId}/associated-incident`, `/incidents`, `/incidents/{incidentId}` |
| POST | `/incidents/{incidentId}/questions` |
| ANY | `/investigations`, `/investigations/{proxy+}` |

`scripts/verify_sandbox_health.py --api-id d0495uwdyh --profile alertchain` passed. The unsigned GET returned 403. The SigV4-signed GET under the recorded AccountFullAccessRole session returned 200 with `{"status":"ok"}`.

Limited-tester access remains unverified. No teammate permissions changed. Verification covered health and route configuration only. The deployment kept `us.amazon.nova-micro-v1:0`; effective model invocation and model-backed investigations remain unverified under the project's regional restrictions. No frontend deployment, attack simulation, Bedrock invocation, GuardDuty enablement, or CloudTrail enablement was performed.
