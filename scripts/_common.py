"""Shared helpers for the Stratus/benign/replay/evaluate scripts.

Every script that touches AWS goes through `aws_session`, which refuses to continue unless
the caller's account is the one passed with --expected-account. No credentials are read
or written here; boto3 uses the named CLI profile (e.g. from `aws login --profile alertchain`).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
DATA = REPO / "data"
STRATUS_DIR = DATA / "stratus"
BENIGN_DIR = DATA / "benign"
LABELS_DIR = DATA / "labels"
EVAL_DIR = DATA / "eval"

if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def add_aws_arguments(parser: argparse.ArgumentParser, *, region: str = "us-east-2",
                      require_account: bool = True) -> None:
    parser.add_argument("--profile", default="alertchain", help="AWS CLI profile (default alertchain)")
    parser.add_argument("--region", default=region)
    parser.add_argument("--expected-account", required=require_account,
                        help="12-digit sandbox account ID; the script stops if it does not match")


def require_expected_account(args: argparse.Namespace) -> None:
    if not args.expected_account:
        sys.exit("--expected-account is required for this action.")


def aws_session(args: argparse.Namespace):
    import boto3

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    account = session.client("sts").get_caller_identity()["Account"]
    if account != args.expected_account:
        sys.exit(f"Refusing to run: profile {args.profile!r} is account {account}, "
                 f"expected {args.expected_account}.")
    return session


def dynamodb_resource(args: argparse.Namespace):
    """Local Floci DynamoDB when --endpoint-url is given (no AWS account involved), else AWS."""
    import boto3

    if args.endpoint_url:
        return boto3.resource("dynamodb", endpoint_url=args.endpoint_url, region_name=args.region,
                              aws_access_key_id="test", aws_secret_access_key="test")
    return aws_session(args).resource("dynamodb")


def add_dynamodb_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--endpoint-url", default="http://localhost:4566",
                        help="DynamoDB endpoint; default is local Floci. Pass '' for real AWS.")
    parser.add_argument("--profile", default="alertchain")
    parser.add_argument("--region", default="us-east-2")
    parser.add_argument("--expected-account", default=None,
                        help="required when --endpoint-url is '' (real AWS)")


def check_dynamodb_target(args: argparse.Namespace) -> None:
    if not args.endpoint_url and not args.expected_account:
        sys.exit("--expected-account is required when writing to real AWS (--endpoint-url '').")
