"""Create (or delete) a dedicated identity for Stratus detonations, kept separate from the
benign/usual identity so attack activity never lands in the benign baseline.

    python scripts/attacker_role.py create --expected-account 281466185607
    python scripts/attacker_role.py delete --expected-account 281466185607

The role is given a NEUTRAL name on purpose: the agent sees the caller ARN in every CloudTrail
event, so a name like "attacker" would leak the ground-truth label. Its real purpose is recorded
only in a tag and in our label files, never in anything the agent reads. It is trusted only by
the account's own sign-in role, limited to 1-hour sessions, and attached to AdministratorAccess
(Stratus warmups create admin users, snapshots, etc.). `scripts/run_stratus.py --assume-role`
assumes it in memory; credentials are never written to disk.
"""

from __future__ import annotations

import argparse
import json
import sys

from _common import add_aws_arguments, aws_session

ROLE_NAME = "data-pipeline-role"
PURPOSE_TAG = {"Key": "alertchain-purpose", "Value": "stratus-detonation-identity"}
ADMIN_POLICY = "arn:aws:iam::aws:policy/AdministratorAccess"


def trust_policy(sign_in_role_arn: str) -> str:
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Principal": {"AWS": sign_in_role_arn},
                       "Action": "sts:AssumeRole"}],
    })


def create(session, args) -> None:
    iam = session.client("iam")
    sign_in = session.client("sts").get_caller_identity()["Arn"]
    # sts ARN (assumed-role/.../session) -> the iam role ARN that can be named in a trust policy.
    role_arn = _role_arn_of(iam, sign_in)
    print(f"Creating role {ROLE_NAME}, trusted by {role_arn}, 1-hour sessions, AdministratorAccess.")
    print("Neutral name on purpose; purpose is in the tag only, never in anything the agent reads.")
    if not args.yes and input(f"Type {args.expected_account} to create it: ").strip() != args.expected_account:
        sys.exit("Stopped. Nothing created.")
    try:
        iam.create_role(RoleName=ROLE_NAME, MaxSessionDuration=3600,
                        AssumeRolePolicyDocument=trust_policy(role_arn), Tags=[PURPOSE_TAG],
                        Description="AlertChain simulated-attacker identity for Stratus Red Team")
    except iam.exceptions.EntityAlreadyExistsException:
        iam.update_assume_role_policy(RoleName=ROLE_NAME, PolicyDocument=trust_policy(role_arn))
        print("Role already existed; refreshed its trust policy.")
    iam.attach_role_policy(RoleName=ROLE_NAME, PolicyArn=ADMIN_POLICY)
    arn = iam.get_role(RoleName=ROLE_NAME)["Role"]["Arn"]
    print(f"Ready: {arn}")
    print(f"Run attacks under it:\n  python scripts/run_stratus.py --expected-account "
          f"{args.expected_account} --assume-role {arn}")


def delete(session, args) -> None:
    iam = session.client("iam")
    if not args.yes and input(f"Type {args.expected_account} to delete {ROLE_NAME}: ").strip() != args.expected_account:
        sys.exit("Stopped. Nothing deleted.")
    try:
        iam.detach_role_policy(RoleName=ROLE_NAME, PolicyArn=ADMIN_POLICY)
    except iam.exceptions.NoSuchEntityException:
        pass
    try:
        iam.delete_role(RoleName=ROLE_NAME)
        print(f"Deleted {ROLE_NAME}.")
    except iam.exceptions.NoSuchEntityException:
        print(f"{ROLE_NAME} does not exist.")


def _role_arn_of(iam, sts_arn: str) -> str:
    """arn:aws:sts::acct:assumed-role/RoleName/session -> that role's real IAM ARN (with path)."""
    if ":assumed-role/" not in sts_arn:
        return sts_arn
    name = sts_arn.split(":assumed-role/", 1)[1].split("/", 1)[0]
    return iam.get_role(RoleName=name)["Role"]["Arn"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("create", "delete"))
    add_aws_arguments(parser)
    parser.add_argument("--yes", action="store_true", help="skip the typed confirmation")
    args = parser.parse_args(argv)
    session = aws_session(args)
    {"create": create, "delete": delete}[args.command](session, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
