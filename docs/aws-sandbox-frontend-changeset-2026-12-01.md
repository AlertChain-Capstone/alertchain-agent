# Sandbox frontend deployment and browser acceptance

On December 1, 2026, SAM staged the reviewed frontend from `feature/haiku-integration-review` at `c27cf12b32231174208e29dd3f4605520a0d519f`. The tracked working tree matched HEAD. AWS CLI 2.40.3 used profile `alertchain` with configured endpoint overrides disabled. STS confirmed account `281466185607` and role `AccountFullAccessRole`. All regional operations used Ohio (`us-east-2`).

## Staged deployment

- Stack ID `arn:aws:cloudformation:us-east-2:281466185607:stack/alertchain-sandbox-web/c9818320-edf3-11f1-9050-06c6c7e66e0f`
- Change-set ID `arn:aws:cloudformation:us-east-2:281466185607:changeSet/samcli-deploy1796176672/071fc509-50d0-44a8-a802-ca3a65d6fa61`
- Change-set status `CREATE_COMPLETE / AVAILABLE`. At staging the new stack was in `REVIEW_IN_PROGRESS`. The December 3 section records the approved execution.
- Artifact `s3://aws-sam-cli-managed-default-samclisourcebucket-36eogzjqafvb/b48a505a136ea05d85b2245e5b2b1cba`, observed version `P0RNxAhCzFvgJUDNaKOu2SgiZXMALSda`. The template references the key without pinning a version.
- ZIP size 153,099 bytes, SHA-256 `41e920db71168644eaae883bf13d59a721eb7b4292dd63fd307be1836edd0acf`. Downloaded bytes matched the build from `scripts/build-sandbox-frontend.ps1`. ZIP integrity and contents checked: signer, HTML, two SVG assets, CSS and two JS bundles. Hosted traffic uses same-origin `/api`; the bundle review found no embedded AWS credentials or secrets. SAM template lint passed.

## Processed resources

| Proposed additions | Purpose |
| --- | --- |
| Site, Stage | Frontend HTTP API and auto-deploying default stage |
| Pool, Domain, Client | Invite-only Cognito Lite email accounts, required authenticator-app MFA, hosted login and public authorization-code client |
| Authorizer, PrivateApi | Cognito issuer and client audience, JWT and openid scope for ANY /api/{proxy+} |
| PublicAssets | Public default route for the site shell and assets |
| Integration, Web | API-to-Lambda integration and Python 3.12 static server/signing proxy |
| InvokeWeb | Allows API Gateway to invoke the proxy from the new site's source ARN |
| WebRole, Logs | Lambda execution role and seven-day log group |

All 13 changes are additions. No existing stack or API name conflict was found. The Cognito domain prefix depends on the generated API ID and can only be confirmed at creation. The backend and audit stacks remained UPDATE_COMPLETE. No backend, data, EventBridge, model or audit resource appears in the change set.

Only Lambda can assume WebRole. Its inline execute-api:Invoke grant is scoped to backend API `d0495uwdyh`, stage `$default`, in the verified account and region. GET paths are `health`, `alerts`, `alerts/*`, `incidents`, `incidents/*` and `investigations/*`. POST paths are `investigations` and `incidents/*/questions`. IAM wildcards cover descendants; the proxy further restricts path shapes before signing. The AWS-managed basic execution policy grants log-writing permissions. The browser receives public login configuration and the backend continues to require AWS_IAM.

## Cost and remaining checks

Staging uses the existing SAM S3 bucket. As an illustrative monthly usage estimate, 10,000 frontend requests averaging 200 ms at 256 MB cost about $0.020 before allowances for HTTP API, Lambda requests and Lambda duration combined. Three direct Cognito Lite monthly active users fit the published free allowance if available. Storage, logs, transfer and downstream backend or inference usage are additional. This estimate is not a spending cap. [API Gateway pricing](https://aws.amazon.com/api-gateway/pricing/) · [Lambda pricing](https://aws.amazon.com/lambda/pricing/) · [Cognito pricing](https://aws.amazon.com/cognito/pricing/)

At staging, live domain creation and browser acceptance were still pending. No users or invitations were created.

## Deployment and verification on December 3, 2026

The approved change set above was executed in Ohio using AWS CLI 2.40.3, profile `alertchain`. Ohio STS confirmed account `281466185607` and role `AccountFullAccessRole` with configured endpoint overrides disabled. Immediately before execution, the stack was in review, the exact change set was available, and all 13 changes were additions. The packaged template matched the reviewed source after accounting for the S3 code location and SAM metadata. The processed permissions and current S3 object version and SHA-256 matched the December 1 record.

| Deployment result | Verified value |
| --- | --- |
| Website | https://wny5wwp30f.execute-api.us-east-2.amazonaws.com/ |
| Stack ID | `arn:aws:cloudformation:us-east-2:281466185607:stack/alertchain-sandbox-web/c9818320-edf3-11f1-9050-06c6c7e66e0f` |
| Stack and resources | CREATE_COMPLETE for the stack and all 13 resources |
| Cognito user pool | `us-east-2_pHRz0UYrX` |
| Deployed artifact | Active frontend Lambda CodeSha256 matched ZIP SHA-256 `41e920db71168644eaae883bf13d59a721eb7b4292dd63fd307be1836edd0acf` from the S3 location and source commit recorded above |
| Execution role | `alertchain-sandbox-web-WebRole-JUBJGRRIKuEs` trusts Lambda and has exactly the reviewed backend invoke policy and AWSLambdaBasicExecutionRole |

Anonymous HTTPS GETs returned 200 for the website root, both SVGs, CSS, main JS and login JS. Every response matched its packaged file byte for byte. The public auth configuration returned 200 with the deployed pool and client. Both anonymous GET /api/health and GET /api/alerts returned 401.

Live Cognito settings require admin-created users and MFA with software-token authentication enabled. All ten backend routes still require AWS_IAM. The backend and audit stacks retained their IDs, UPDATE_COMPLETE status and last-update timestamps across deployment. The dedicated trail reported IsLogging=false.

### December 3 invited-user browser results

The user reported completing Cognito sign-in and MFA. Verification continued in their exact, already-open Chrome tab on the deployed site via the Windows Chrome window. The tab showed the signed-in dashboard and Sign out control. The sign-in and MFA challenge steps themselves were user-observed.

- **Browse and search passed.** All time showed two November 30 alerts. Searching for `04a0d840` narrowed the list to the retained synthetic DescribeParameters alert.
- **Filters passed.** Amazon GuardDuty returned an empty result for that search. AWS CloudTrail, Low severity and New status together returned the matching alert. Clear filters emptied search, reset severity, source and status to All, and restored Last 24 hours. Selecting All time again restored both rows.
- **Detail and raw event passed.** The detail screen displayed the normalized alert and raw-event JSON for `04a0d840-75bd-5460-9a76-f9bdb8d9bb04`. Chrome Network showed HTTP 200 for the same-origin alerts list, alert detail, raw-event and associated-incident reads. The observed empty filtered list also returned 200.
- **Authenticated health remains unverified.** The app exposed no health action. Chrome's request editor offered “Edit and resend as fetch,” which would place the authenticated request in editable code. No credential-bearing request was copied or exported. Sign-out was checked separately below. No investigation or Ask submission was made.

### December 3 sign-out and anonymous access results

Clicked **Sign out** in the existing signed-in Chrome tab. The site returned to the **AlertChain sandbox** screen with a **Sign in** button.

| Check in that same signed-out tab | Observed result |
| --- | --- |
| GET `/api/alerts` | Chrome Network showed HTTP 401. The page displayed only `{"message":"Unauthorized"}`. |
| GET `/api/health` | Chrome Network showed HTTP 401 with the same denial body. |
| Revisit `/#/alerts/04a0d840-75bd-5460-9a76-f9bdb8d9bb04` | The alert URL stayed in the address bar. The page showed only the sign-in screen. The normalized detail, event name and raw JSON were absent. |

The tab was left signed out on the alert URL. Authenticated GET `/api/health` remains unverified.
