"""Normal admin activity from our usual identity, for baselines and false-positive testing.

    python scripts/benign_activity.py setup    --expected-account 281466185607   # once
    python scripts/benign_activity.py run      --expected-account 281466185607   # daily
    python scripts/benign_activity.py collect  --expected-account 281466185607   # >=15 min after runs
    python scripts/benign_activity.py teardown --expected-account 281466185607   # when finished

`run` does ordinary work (caller identity, list buckets, describe instances, read our own
parameter, list our bucket, list IAM users) plus three BENIGN TWINS that hit the same
detection rules as attacks:
  - CreateAccessKey + DeleteAccessKey on our service user  (twin of iam-backdoor-user)
  - GetParameters WithDecryption on our own SecureString     (twin of ssm-retrieve-securestring-parameters)
  - PutBucketPolicy (TLS-only deny) on our own bucket        (twin of s3-backdoor-bucket-policy)
Our sign-in is an assumed role with no access keys of its own, so "rotate own key" is done on
the service user. The new key is deleted in the same run; its secret is never printed or saved.

`collect` pulls each run's window from CloudTrail and keeps only calls this script made
(user-agent marker), saving data/benign/<run>.json and <run>.meta.json. Replay later replaces
that marker so the agent cannot tell benign from attack by user agent.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime, timedelta

from _common import BENIGN_DIR, add_aws_arguments, aws_session, require_expected_account

MARKER = "alertchain-benign"
SERVICE_USER = "ops-reporting-svc"
PARAMETER = "/ops/reporting/db-password"
BUCKET_PREFIX = "ops-reports"
RUNS = BENIGN_DIR / "runs.jsonl"
FIXTURES = BENIGN_DIR / "fixtures.json"
GLOBAL_REGION = "us-east-1"

TWINS = {
    "CreateAccessKey": "aws.persistence.iam-backdoor-user",
    "GetParameters": "aws.credential-access.ssm-retrieve-securestring-parameters",
    "PutBucketPolicy": "aws.exfiltration.s3-backdoor-bucket-policy",
}


def now() -> datetime:
    return datetime.now(UTC)


def clients(session):
    from botocore.config import Config

    cfg = Config(user_agent_extra=MARKER)
    return {name: session.client(name, config=cfg) for name in ("sts", "s3", "ec2", "ssm", "iam")}


def load_fixtures() -> dict:
    if not FIXTURES.is_file():
        sys.exit("No fixtures yet. Run `benign_activity.py setup` first.")
    return json.loads(FIXTURES.read_text(encoding="utf-8"))


def setup(session, args) -> None:
    account = session.client("sts").get_caller_identity()["Account"]
    bucket = f"{BUCKET_PREFIX}-{account}-{args.region}"
    print("Creates (all free or near-free, removed by `teardown`):")
    print(f"  IAM user        {SERVICE_USER}   (no keys, no console password, no policies)")
    print(f"  SSM parameter   {PARAMETER}   (SecureString, aws/ssm key, standard tier: free)")
    print(f"  S3 bucket       {bucket}   (empty, private, default encryption: ~$0)")
    if not args.yes and input(f"Type {account} to create them: ").strip() != account:
        sys.exit("Stopped. Nothing created.")
    c = clients(session)
    try:
        c["iam"].create_user(UserName=SERVICE_USER, Tags=[{"Key": "purpose", "Value": "reporting"}])
    except c["iam"].exceptions.EntityAlreadyExistsException:
        pass
    c["ssm"].put_parameter(Name=PARAMETER, Type="SecureString", Overwrite=True,
                           Value="reporting-" + now().strftime("%Y%m%d%H%M%S"))
    try:
        kwargs = {} if args.region == "us-east-1" else {
            "CreateBucketConfiguration": {"LocationConstraint": args.region}}
        c["s3"].create_bucket(Bucket=bucket, **kwargs)
    except (c["s3"].exceptions.BucketAlreadyOwnedByYou,):
        pass
    c["s3"].put_public_access_block(Bucket=bucket, PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True,
        "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
    BENIGN_DIR.mkdir(parents=True, exist_ok=True)
    FIXTURES.write_text(json.dumps({"account": account, "region": args.region, "bucket": bucket,
                                    "service_user": SERVICE_USER, "parameter": PARAMETER},
                                   indent=2), encoding="utf-8")
    print(f"Fixtures ready -> {FIXTURES}")


def tls_only_policy(bucket: str) -> str:
    return json.dumps({"Version": "2012-10-17", "Statement": [{
        "Sid": "DenyInsecureTransport", "Effect": "Deny", "Principal": "*", "Action": "s3:*",
        "Resource": [f"arn:aws:s3:::{bucket}", f"arn:aws:s3:::{bucket}/*"],
        "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]})


def run(session, args) -> None:
    fx = load_fixtures()
    c = clients(session)
    start = now()
    steps: list[str] = []

    def step(name, fn):
        try:
            fn()
            steps.append(name)
        except Exception as exc:  # one denied call should not stop a day's activity
            steps.append(f"{name}: FAILED {type(exc).__name__}")
        time.sleep(1)

    step("GetCallerIdentity", lambda: c["sts"].get_caller_identity())
    step("ListBuckets", lambda: c["s3"].list_buckets())
    step("DescribeInstances", lambda: c["ec2"].describe_instances(MaxResults=5))
    step("GetParameter", lambda: c["ssm"].get_parameter(Name=fx["parameter"]))
    step("ListObjectsV2", lambda: c["s3"].list_objects_v2(Bucket=fx["bucket"], MaxKeys=10))
    step("ListUsers", lambda: c["iam"].list_users(MaxItems=20))
    # Benign twins
    step("GetParameters(WithDecryption)", lambda: c["ssm"].get_parameters(
        Names=[fx["parameter"]], WithDecryption=True))

    def rotate():
        key = c["iam"].create_access_key(UserName=fx["service_user"])["AccessKey"]["AccessKeyId"]
        time.sleep(2)
        c["iam"].delete_access_key(UserName=fx["service_user"], AccessKeyId=key)

    step("CreateAccessKey+DeleteAccessKey", rotate)
    step("PutBucketPolicy(TLS-only)", lambda: c["s3"].put_bucket_policy(
        Bucket=fx["bucket"], Policy=tls_only_policy(fx["bucket"])))

    end = now()
    run_id = start.strftime("%Y%m%dT%H%M%SZ")
    with RUNS.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"run_id": run_id, "start": start.isoformat(), "end": end.isoformat(),
                            "region": args.region, "steps": steps, "collected": False}) + "\n")
    print(f"Run {run_id}: " + "; ".join(steps))
    print("Run `benign_activity.py collect` in 15+ minutes to save its CloudTrail events.")


def collect(session, args) -> None:
    if not RUNS.is_file():
        sys.exit("No runs recorded yet.")
    runs = [json.loads(line) for line in RUNS.read_text(encoding="utf-8").splitlines() if line.strip()]
    arn = session.client("sts").get_caller_identity()["Arn"]
    regions = sorted({args.region, GLOBAL_REGION})
    for r in runs:
        if r.get("collected"):
            continue
        end = datetime.fromisoformat(r["end"])
        if now() - end < timedelta(minutes=args.min_age_minutes):
            print(f"  {r['run_id']}: too recent, CloudTrail may still be catching up; skipped")
            continue
        start = datetime.fromisoformat(r["start"]) - timedelta(seconds=30)
        events = []
        for region in regions:
            ct = session.client("cloudtrail", region_name=region)
            for page in ct.get_paginator("lookup_events").paginate(
                    StartTime=start, EndTime=end + timedelta(minutes=2)):
                events += page.get("Events", [])
                time.sleep(0.6)
        ours, twins = [], {}
        for e in events:
            rec = json.loads(e["CloudTrailEvent"])
            if MARKER not in (rec.get("userAgent") or "") or rec.get("userIdentity", {}).get("arn") != arn:
                continue
            if rec["eventID"] in {o["EventId"] for o in ours}:
                continue
            e["EventTime"] = e["EventTime"].isoformat() if isinstance(e.get("EventTime"), datetime) else e.get("EventTime")
            ours.append(e)
            if rec["eventName"] in TWINS:
                twins[rec["eventID"]] = TWINS[rec["eventName"]]
        (BENIGN_DIR / f"{r['run_id']}.json").write_text(
            json.dumps({"Events": ours}, indent=2, default=str), encoding="utf-8")
        (BENIGN_DIR / f"{r['run_id']}.meta.json").write_text(json.dumps(
            {**r, "collected": True, "event_count": len(ours), "twin_event_ids": twins}, indent=2),
            encoding="utf-8")
        r["collected"] = True
        print(f"  {r['run_id']}: {len(ours)} events ({len(twins)} benign twins)")
    RUNS.write_text("".join(json.dumps(r) + "\n" for r in runs), encoding="utf-8")


def teardown(session, args) -> None:
    fx = load_fixtures()
    print(f"Deletes: IAM user {fx['service_user']}, parameter {fx['parameter']}, bucket {fx['bucket']}")
    if not args.yes and input(f"Type {fx['account']} to delete them: ").strip() != fx["account"]:
        sys.exit("Stopped. Nothing deleted.")
    c = clients(session)
    for key in c["iam"].list_access_keys(UserName=fx["service_user"])["AccessKeyMetadata"]:
        c["iam"].delete_access_key(UserName=fx["service_user"], AccessKeyId=key["AccessKeyId"])
    c["iam"].delete_user(UserName=fx["service_user"])
    c["ssm"].delete_parameter(Name=fx["parameter"])
    c["s3"].delete_bucket_policy(Bucket=fx["bucket"])
    objects = c["s3"].list_objects_v2(Bucket=fx["bucket"]).get("Contents", [])
    if objects:
        c["s3"].delete_objects(Bucket=fx["bucket"], Delete={"Objects": [{"Key": o["Key"]} for o in objects]})
    c["s3"].delete_bucket(Bucket=fx["bucket"])
    FIXTURES.unlink()
    print("Fixtures removed. Captured data in data/benign/ is kept.")


def status(args) -> int:
    """Local-only: has a benign run happened today, and how much is collected? No AWS calls."""
    from datetime import date

    runs = [json.loads(line) for line in RUNS.read_text(encoding="utf-8").splitlines()
            if line.strip()] if RUNS.is_file() else []
    today = datetime.now(UTC).date().isoformat()
    today_runs = [r for r in runs if r["start"].startswith(today)]
    uncollected = [r for r in runs if not r.get("collected")]
    days = sorted({r["start"][:10] for r in runs})
    print(f"fixtures: {'present' if FIXTURES.is_file() else 'MISSING (run setup)'}")
    print(f"runs total: {len(runs)} across {len(days)} day(s) {days}")
    print(f"today ({today}): {'DONE (' + str(len(today_runs)) + ' run)' if today_runs else 'NOT RUN YET'}")
    print(f"uncollected runs: {len(uncollected)}")
    # Machine-readable last line for quick checks.
    print(f"STATUS today_done={bool(today_runs)} days={len(days)} uncollected={len(uncollected)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("setup", "run", "collect", "teardown", "status"))
    add_aws_arguments(parser, require_account=False)  # status needs no AWS; enforced below otherwise
    parser.add_argument("--yes", action="store_true", help="skip typed confirmation (setup/teardown)")
    parser.add_argument("--min-age-minutes", type=int, default=15)
    args = parser.parse_args(argv)
    BENIGN_DIR.mkdir(parents=True, exist_ok=True)
    if args.command == "status":
        return status(args)
    require_expected_account(args)
    session = aws_session(args)
    {"setup": setup, "run": run, "collect": collect, "teardown": teardown}[args.command](session, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
