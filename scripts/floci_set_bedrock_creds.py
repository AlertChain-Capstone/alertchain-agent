"""Point the Floci backend Lambda at the long-lived Bedrock access key (from
scripts/bedrock_local_user.py), so local "Investigate" works without re-supplying creds.

    python scripts/floci_set_bedrock_creds.py
    python scripts/floci_set_bedrock_creds.py --model-id us.anthropic.claude-haiku-4-5-20251001-v1:0

Reads ~/.alertchain/bedrock-local.env and updates only the BEDROCK_AWS_* / BEDROCK_REGION
(and BEDROCK_MODEL_ID when --model-id is given) variables on the deployed Floci function,
leaving every other env var in place. No real AWS account is touched (Floci endpoint only).
Re-run after a `bedrock_local_user.py create`.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import boto3

ENV_FILE = Path.home() / ".alertchain" / "bedrock-local.env"
FUNCTION = os.environ.get("FLOCI_FUNCTION", "alertchain-backend")
ENDPOINT = os.environ.get("FLOCI_ENDPOINT", "http://localhost:4566")


def read_env_file() -> dict[str, str]:
    if not ENV_FILE.is_file():
        raise SystemExit(f"{ENV_FILE} not found. Run scripts/bedrock_local_user.py create first.")
    out = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model-id", help="also set BEDROCK_MODEL_ID (e.g. a Claude Haiku profile)")
    args = parser.parse_args(argv)

    creds = read_env_file()
    lam = boto3.client("lambda", endpoint_url=ENDPOINT, region_name="us-east-2",
                       aws_access_key_id="test", aws_secret_access_key="test")
    current = lam.get_function_configuration(FunctionName=FUNCTION).get("Environment", {}).get("Variables", {})
    updated = dict(current)
    updated["BEDROCK_AWS_ACCESS_KEY_ID"] = creds["BEDROCK_AWS_ACCESS_KEY_ID"]
    updated["BEDROCK_AWS_SECRET_ACCESS_KEY"] = creds["BEDROCK_AWS_SECRET_ACCESS_KEY"]
    updated["BEDROCK_AWS_SESSION_TOKEN"] = ""  # static key has no session token
    if creds.get("BEDROCK_REGION"):
        updated["BEDROCK_REGION"] = creds["BEDROCK_REGION"]
    if args.model_id:
        updated["BEDROCK_MODEL_ID"] = args.model_id
    lam.update_function_configuration(FunctionName=FUNCTION, Environment={"Variables": updated})
    print(f"Updated {FUNCTION} Bedrock credentials (key {creds['BEDROCK_AWS_ACCESS_KEY_ID']})"
          + (f" and model {args.model_id}" if args.model_id else "") + ".")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
