"""Serve the Vite bundle and sign only approved sandbox API operations."""
import base64
import http.client
import json
import os
from pathlib import Path
import re
from urllib.parse import parse_qsl, quote, urlencode

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

HOST = "d0495uwdyh.execute-api.us-east-2.amazonaws.com"
SITE = Path(__file__).parent / "public"
ID = r"[A-Za-z0-9_:-][A-Za-z0-9._:-]{0,127}"
READ = re.compile(rf"/(?:health|alerts(?:/{ID}(?:/(?:raw-event|associated-incident))?)?|incidents(?:/{ID})?|investigations/{ID})")
WRITE = re.compile(rf"/(?:investigations|incidents/{ID}/questions)")
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}


def reply(status, body, content_type="application/json"):
    return {"statusCode": status, "body": body, "headers": {
        "Content-Type": content_type, "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "frame-ancestors 'none'; base-uri 'none'; object-src 'none'",
    }}


def upstream_failure(method, timed_out):
    message = "Timed out waiting for the backend." if timed_out else "Backend connection failed."
    if method == "POST":
        message += " Completion is unknown. The backend may still be processing this submission."
    return reply(504 if timed_out else 502, json.dumps({"error": {"message": message}}))


def forward(method, path, query, body):
    # Encode spaces as %20 before signing; browser URLSearchParams uses '+'.
    query = urlencode(parse_qsl(query, keep_blank_values=True), quote_via=quote)
    target = path + ("?" + query if query else "")
    headers = {"Content-Type": "application/json"} if body is not None else {}
    request = AWSRequest(method=method, url=f"https://{HOST}{target}", data=body, headers=headers)
    SigV4Auth(boto3.Session().get_credentials().get_frozen_credentials(),
              "execute-api", "us-east-2").add_auth(request)
    connection = http.client.HTTPSConnection(HOST, timeout=26)
    try:
        connection.request(method, target, body=body, headers=dict(request.headers))
        response = connection.getresponse()
        if response.status == 504:
            return upstream_failure(method, timed_out=True)
        return reply(response.status, response.read().decode("utf-8"))
    except TimeoutError:
        return upstream_failure(method, timed_out=True)
    except (OSError, http.client.HTTPException):
        return upstream_failure(method, timed_out=False)
    finally:
        connection.close()


def handler(event, context):
    path = event["rawPath"]
    ctx = event["requestContext"]
    method = ctx["http"]["method"]
    if path.startswith("/api/"):
        claims = ctx.get("authorizer", {}).get("jwt", {}).get("claims", {})
        if (event.get("routeKey") != "ANY /api/{proxy+}" or claims.get("token_use") != "access"
                or claims.get("client_id") != os.environ["CLIENT_ID"] or not claims.get("sub")):
            return reply(403, '{"error":{"message":"Sign-in required."}}')
        path = path[4:]
        if method == "GET" and READ.fullmatch(path):
            return forward(method, path, event.get("rawQueryString", ""), None)
        if method == "POST" and WRITE.fullmatch(path):
            body = event.get("body") or ""
            if event.get("isBase64Encoded") or len(body.encode()) > 8192:
                return reply(400, '{"error":{"message":"Invalid JSON body."}}')
            return forward(method, path, "", body.encode())
        return reply(404, '{}')
    if method != "GET":
        return reply(405, '{}')
    if path == "/auth-config":
        return reply(200, json.dumps({"authority": os.environ["ISSUER"], "clientId": os.environ["CLIENT_ID"],
                                      "domain": os.environ["LOGIN_DOMAIN"]}))
    if path == "/":
        path = "/index.html"
    if not re.fullmatch(r"/(?:index\.html|favicon\.svg|icons\.svg|assets/[\w.-]+)", path):
        return reply(404, '{}')
    file = SITE / path[1:]
    if not file.is_file() or file.suffix not in TYPES:
        return reply(404, '{}')
    result = reply(200, base64.b64encode(file.read_bytes()).decode(), TYPES[file.suffix])
    result["isBase64Encoded"] = True
    if path.startswith("/assets/"):
        result["headers"]["Cache-Control"] = "public,max-age=31536000,immutable"
    return result
