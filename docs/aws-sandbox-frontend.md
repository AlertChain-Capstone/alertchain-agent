# Three-person sandbox frontend

## Recommendation

Use a separate Ohio stack named `alertchain-sandbox-web`. A small Lambda serves the compiled Vite site over an API Gateway HTTP API and forwards authenticated application requests to the existing backend. This gives the team a single HTTPS URL with an AWS-managed certificate. The React app already uses hash routes and relative API bases. Packaging its assets with the signer keeps this low-traffic sandbox to one runtime, with no custom domain, CDN, public S3 bucket or deployment pipeline to operate.

The repository's existing S3 website deployment targets local Floci. Read-only inspection in account `281466185607` found the application, audit and SAM artifact stacks, no Ohio Amplify app or Cognito pool, and no CloudFront distribution. The backend API `d0495uwdyh` uses the `$default` stage and AWS_IAM on all ten routes.

## Access

1. The browser loads public UI assets. Sign in takes the user to the sandbox Cognito Lite hosted UI with authorization code flow and PKCE. Self-registration is disabled. Use one admin-invited account per teammate. On first sign-in, change the temporary password and enroll an authenticator for TOTP MFA. Subsequent logins use the individual account and authenticator.
2. The browser holds the Cognito token in memory. Only the short-lived OAuth transaction state and PKCE verifier use session storage. Refreshing the page requires returning through sign-in; Cognito hosted sessions can make that redirect quick. Sign out clears the app session and visits Cognito logout. Access-token validity is 15 minutes. A previously issued bearer token may remain usable until expiration.
3. Requests to same-origin `/api/…` carry the access token. The frontend gateway validates issuer, client audience and scope. The proxy additionally requires an access token for this client and a subject. It allows only the application's known routes, strips browser headers and uses its own Lambda role to SigV4-sign one HTTPS request to the fixed Ohio backend. The browser never receives AWS access keys or a session token. No backend CORS or authorizer update is needed. [AWS HTTP API JWT authorization](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-jwt-authorizer.html)
4. All three users have the same sandbox permissions. These include alert and incident reads, investigation polling, and the explicit Investigate and Ask actions. Those last two actions can incur model charges. The signer itself gets only execute-api access to the listed backend methods and paths, plus runtime logging. Backend IAM sees the web role; the web application authenticates each person. Direct IAM access already granted to other principals is independent of Cognito membership.

## Resources and cost

The standalone template adds an HTTP API, automatic default stage, two routes, JWT authorizer, Lambda integration and invoke permission; one Lambda, its execution role and a seven-day log group; and a Cognito pool, public app client and hosted login domain. SAM uses an artifact bucket at deployment time. Application tables, backend Lambda, backend API, model configuration and the audit trail are outside this stack.

Illustrative monthly frontend charges before applicable free allowances: 10,000 small billable HTTP API requests at USD 1 per million cost about USD 0.01. At 256 MB and 200 ms average, 10,000 Lambda requests cost about USD 0.002 in requests plus USD 0.0083 in compute. Three locally authenticated Cognito users fit within the advertised 10,000 MAU Lite free allowance if the account has allowance remaining. Traffic, data transfer, logs, artifact storage, invitation email and underlying backend usage can add cost. This is a traffic example, not a spending cap. [API Gateway pricing](https://aws.amazon.com/api-gateway/pricing/) · [Lambda pricing](https://aws.amazon.com/lambda/pricing/) · [Cognito pricing](https://aws.amazon.com/cognito/pricing/)

## Local review

~~~powershell
npm ci
./scripts/build-sandbox-frontend.ps1
sam validate --lint --template-file infra/frontend/template.yaml --region us-east-2
npm test
npm run lint
python -m pytest scripts/tests/test_frontend_host.py
python -m zipfile -e dist/sandbox-web.zip test-results/hosted-browser
node tests/sandbox-login.browser.js test-results/hosted-browser/public
~~~

The browser test uses installed Edge (override with PW_CHANNEL) and intercepts all HTTP locally. It exercises the extracted ZIP through sign-in, PKCE exchange, alert browse/detail/raw reads, investigation submission and recovery by known ID, Ask submission, token expiry and sign-out. Delayed simulated timeouts must produce one POST per action. The proxy tests cover timeouts before headers, while reading the body, and a 504 from the backend gateway.

The hosted Vite configuration disables env-file loading and automatic environment exposure, pins both API aliases to same-origin `/api`, and sets mock mode to false. Static JS, CSS, the login chunk, index, favicon and icon sprite belong under `public/` in the ZIP, alongside the server-side `web.py` at its root. Local Floci and mock builds use the ordinary Vite configuration.

## Timeouts and recovery

The proxy socket timeout is 26 seconds. A socket timeout or upstream 504 returns HTTP 504. A POST with a missing response has unknown completion: the backend may still be running. Neither the proxy nor the browser automatically resubmits. If an investigation ID was received, keep the investigation URL and reopen it to resume GET polling. If the ID was lost, have the operator check for an existing run for that alert before starting another.

Ask is synchronous. Once a response has been lost, the existing API has no answer ID or retrieval route. The UI keeps the question and explains the uncertainty. A manual resubmission is a new request and can incur another inference charge.

## Rollout after approval

1. Build the reviewed ZIP. Use a clean AWS CLI/SAM shell with profile `alertchain`, configured endpoint overrides disabled, and STS account `281466185607` verified. Recheck availability of the stack name and the existing Ohio SAM artifact bucket.
2. Stage a change set for review with `sam deploy --template-file infra/frontend/template.yaml --stack-name alertchain-sandbox-web --region us-east-2 --profile alertchain --resolve-s3 --capabilities CAPABILITY_IAM --no-execute-changeset`. This later step uploads the ZIP and creates a change set. Inspect that only the new frontend resources are proposed; confirm execution separately. Record the resulting SiteUrl and UserPoolId.
3. Have an authorized administrator invite **only the three agreed email addresses** using Cognito's Create user flow with email delivery. Distribute the SiteUrl. Passwords, enrollment codes and authenticator secrets belong with the individual user.
4. Live acceptance: verify anonymous `/api/health` is denied and direct unsigned backend health still returns 403. Sign in as one invited user with MFA, check hosted health, browse a known alert and its raw event, check sign-out and that the anonymous browser cannot read the API. Recheck all ten backend route authorizers. Keep model-backed controls outside this acceptance run. Verify invitation delivery, callbacks, JWT validation, actual role permissions and data retrieval in Ohio. These live checks remain pending.
