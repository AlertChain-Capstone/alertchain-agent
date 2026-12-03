# Sandbox API access

For first backend verification, each of the three testers signs in with their own
federated AWS identity and uses temporary credentials to sign a GET request.
API Gateway checks SigV4 and the caller's effective `execute-api:Invoke`
permission before passing a request to Lambda. This includes the health endpoint,
incident questions, and both investigation catch-all routes.

The stack configures gateway enforcement. It creates no tester identities or grants.
Have the account administrator assign the three testers a sandbox role or permission
set with this identity-policy statement after the API ID is known. Replace
`API_ID` with the physical ID of the stack's `HttpApi` resource.

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Action": "execute-api:Invoke",
    "Resource": "arn:aws:execute-api:us-east-2:281466185607:API_ID/$default/GET/health"
  }]
}
```

This grant covers only health. Existing broader grants, including administrative
roles, may already permit other routes. Review effective permissions if the sandbox
must be limited to exactly these three people. Keep model-backed routes outside
the tester grant while cross-Region inference remains pending.

## First deployment and verification (historical Nova configuration)

For the proposed Haiku update to the existing stack, use [the integration review](aws-haiku-integration-review.md).

1. Use the approved `alertchain` profile in account `281466185607`, region
   `us-east-2`. From a clean PowerShell session with the login-capable CLI first
   on PATH, set `$env:AWS_PROFILE='alertchain'` and
   `$env:AWS_IGNORE_CONFIGURED_ENDPOINT_URLS='true'`. Verify STS and recheck named
   resources before deploying. Prepare the vendored Linux Python 3.12 packages.
2. After approval run `.\scripts\deploy.ps1 -StackName alertchain-sandbox -ExpectedAccountId 281466185607 -Region us-east-2`.
   Review the change set. Use template defaults, including empty endpoint and
   credential overrides and the existing Nova Micro profile. API authentication
   adds no stack resources or parameters.
3. Read the API ID from the stack and distribute it to the testers. A deployer can
   use `aws apigatewayv2 get-routes --api-id API_ID --region us-east-2 --profile alertchain --query 'Items[].[RouteKey,AuthorizationType]'`
   to confirm every application route reports `AWS_IAM`.
4. Each tester signs in to their own profile. With the Python environment from
   `backend/requirements-dev.txt` (login-capable boto3/botocore and CRT), run
   `python scripts/verify_sandbox_health.py --api-id API_ID --profile alertchain`.
   The verifier sends an unsigned GET and expects 403, then signs the same GET and
   checks for 200 and the expected JSON. It prints no credentials. If a separate
   identity without invoke permission is available, repeat with its profile and
   confirm that the signed GET also receives 403. No model call is needed.

## Browser access

The React clients send unsigned fetch requests. Pointing the current frontend at
AWS will produce an authorization failure. The Floci package helper stages the
same routes without the IAM authorizer for the local demo. Both bootstrap and
updates use that helper. Mock mode remains available.

For the hosted frontend, use the team's OIDC identity provider, or a Cognito user
pool restricted to invited team members. Use authorization code with PKCE for the
browser, send an access token in the Authorization header, and configure an HTTP
API JWT authorizer with the exact issuer, audience and route scopes. Update all
three frontend API clients and allow the hosted HTTPS origin and Authorization
header in CORS. CORS controls browser response access. An API key identifies an
application and cannot establish which team member made a request. Keep AWS
credentials and client secrets out of frontend configuration.
