"""Verify anonymous denial and signed sandbox health after deployment."""

import argparse
from http.client import HTTPSConnection
import json
import re

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

REGION = "us-east-2"


def verify(api_id, profile):
    if not re.fullmatch(r"[a-z0-9]+", api_id):
        raise ValueError("Expected the API ID from the sandbox stack")
    host = f"{api_id}.execute-api.{REGION}.amazonaws.com"
    conn = HTTPSConnection(host, timeout=30)
    try:
        conn.request("GET", "/health")
        response = conn.getresponse()
        response.read()
        if response.status != 403:
            raise RuntimeError(f"Unsigned GET /health returned {response.status}, expected 403")
        session = boto3.Session(profile_name=profile, region_name=REGION)
        creds = session.get_credentials()
        if creds is None:
            raise RuntimeError(f"No credentials for profile {profile}")
        request = AWSRequest(method="GET", url=f"https://{host}/health")
        SigV4Auth(creds.get_frozen_credentials(), "execute-api", REGION).add_auth(request)
        conn.request("GET", "/health", headers=dict(request.headers))
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Signed GET /health returned {response.status}, expected 200")
        if json.loads(response.read()) != {"status": "ok"}:
            raise RuntimeError("Unexpected signed health response")
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-id", required=True)
    parser.add_argument("--profile", default="alertchain")
    args = parser.parse_args()
    verify(args.api_id, args.profile)
    print("Unsigned request denied (403). Signed GET /health passed (200).")
