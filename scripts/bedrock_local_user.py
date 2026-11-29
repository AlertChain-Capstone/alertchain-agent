"""Create (or delete) a dedicated IAM user with a long-lived access key scoped to ONLY
bedrock:InvokeModel on Nova Micro, for local Floci runs where the Lambda can't assume a role.

    python scripts/bedrock_local_user.py create --expected-account 281466185607
    python scripts/bedrock_local_user.py delete --expected-account 281466185607

Why: on real AWS the backend Lambda uses its execution role for Bedrock (no creds). Floci only
emulates AWS, so the local Lambda must be handed real credentials. `aws login` tokens expire
hourly; this user's access key does not, so local "Investigate" keeps working until you delete it.

The secret is written to ~/.alertchain/bedrock-local.env (outside the repo) and NEVER printed or
committed. It is a long-lived credential scoped to Bedrock invoke only -- delete it when done.
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path

from _common import add_aws_arguments, aws_session

USER = "alertchain-bedrock-local"
POLICY = "bedrock-invoke-nova-micro"
ENV_FILE = Path.home() / ".alertchain" / "bedrock-local.env"


def policy_doc() -> str:
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
            "Resource": [
                "arn:aws:bedrock:*:*:inference-profile/us.amazon.nova-micro-v1:0",
                "arn:aws:bedrock:us-east-1::foundation-model/amazon.nova-micro-v1:0",
                "arn:aws:bedrock:us-east-2::foundation-model/amazon.nova-micro-v1:0",
                "arn:aws:bedrock:us-west-2::foundation-model/amazon.nova-micro-v1:0",
            ],
        }],
    })


def write_env(account: str, region: str, key_id: str, secret: str) -> None:
    ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    ENV_FILE.write_text(
        f"# AlertChain local Bedrock credentials (IAM user {USER}, account {account}).\n"
        f"# Long-lived; scoped to bedrock:InvokeModel on Nova Micro. Do not commit or share.\n"
        f"BEDROCK_AWS_ACCESS_KEY_ID={key_id}\n"
        f"BEDROCK_AWS_SECRET_ACCESS_KEY={secret}\n"
        f"BEDROCK_REGION={region}\n",
        encoding="utf-8",
    )
    try:
        os.chmod(ENV_FILE, stat.S_IRUSR | stat.S_IWUSR)  # owner-only
    except OSError:
        pass


def create(session, args) -> None:
    iam = session.client("iam")
    try:
        iam.create_user(UserName=USER, Tags=[{"Key": "purpose", "Value": "alertchain-local-bedrock"}])
    except iam.exceptions.EntityAlreadyExistsException:
        pass
    iam.put_user_policy(UserName=USER, PolicyName=POLICY, PolicyDocument=policy_doc())
    # One active key per user: remove any existing before issuing a fresh one.
    for k in iam.list_access_keys(UserName=USER)["AccessKeyMetadata"]:
        iam.delete_access_key(UserName=USER, AccessKeyId=k["AccessKeyId"])
    key = iam.create_access_key(UserName=USER)["AccessKey"]
    write_env(args.expected_account, args.region, key["AccessKeyId"], key["SecretAccessKey"])
    print(f"Created IAM user {USER} with a Bedrock-only access key {key['AccessKeyId']}.")
    print(f"Secret written to {ENV_FILE} (owner-only; not committed; secret not shown here).")
    print("Next: wire it into the Floci Lambda with scripts/floci_set_bedrock_creds.py")


def delete(session, args) -> None:
    iam = session.client("iam")
    try:
        for k in iam.list_access_keys(UserName=USER)["AccessKeyMetadata"]:
            iam.delete_access_key(UserName=USER, AccessKeyId=k["AccessKeyId"])
        try:
            iam.delete_user_policy(UserName=USER, PolicyName=POLICY)
        except iam.exceptions.NoSuchEntityException:
            pass
        iam.delete_user(UserName=USER)
        print(f"Deleted {USER}.")
    except iam.exceptions.NoSuchEntityException:
        print(f"{USER} does not exist.")
    if ENV_FILE.is_file():
        ENV_FILE.unlink()
        print(f"Removed {ENV_FILE}.")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("create", "delete"))
    add_aws_arguments(parser)
    args = parser.parse_args(argv)
    session = aws_session(args)
    {"create": create, "delete": delete}[args.command](session, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
