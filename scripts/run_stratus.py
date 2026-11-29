"""Detonate Stratus Red Team techniques in the sandbox and capture their real CloudTrail events.

    python scripts/run_stratus.py --expected-account 281466185607
    python scripts/run_stratus.py --expected-account 281466185607 --only aws.defense-evasion.cloudtrail-stop
    python scripts/run_stratus.py --expected-account 281466185607 --cleanup-only

For each technique: `stratus show` -> warmup -> detonate -> wait for CloudTrail ->
`lookup-events` for the detonation window -> save data/stratus/<technique>.json and
<technique>.label.json -> revert -> cleanup. Cleanup runs even when a step fails, and
`stratus status` is printed at the end so nothing is left behind unnoticed.

Asks you to type the account ID before the first detonation. Credentials stay in memory:
temporary keys from `aws configure export-credentials` are passed to Stratus as
environment variables only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from _common import STRATUS_DIR, add_aws_arguments, aws_session, require_expected_account

TECHNIQUES = (
    "aws.defense-evasion.cloudtrail-stop",
    "aws.persistence.iam-backdoor-user",
    "aws.persistence.iam-create-admin-user",
    "aws.persistence.iam-create-user-login-profile",
    "aws.credential-access.ssm-retrieve-securestring-parameters",
    "aws.credential-access.secretsmanager-retrieve-secrets",
    "aws.exfiltration.s3-backdoor-bucket-policy",
    "aws.exfiltration.ec2-share-ebs-snapshot",
)

# Stratus sets this in its AWS SDK user agent, which is how detonation calls are picked out of
# the account's CloudTrail history. Replay scrubs it before the agent sees the event.
STRATUS_UA = "stratus-red-team"
# Services whose CloudTrail events are recorded in us-east-1 regardless of the API region.
GLOBAL_SERVICE_REGION = "us-east-1"
# Where the checksum-verified v2.38.2 release was extracted.
DEFAULT_STRATUS_BIN = Path.home() / "tools" / "stratus-red-team" / "v2.38.2" / "bin" / "stratus.exe"


def now() -> datetime:
    return datetime.now(UTC)


def iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_time(value: str | datetime) -> datetime:
    """Any CloudTrail/label timestamp (UTC 'Z' or a local offset) as an aware UTC datetime."""
    if isinstance(value, datetime):
        return value.astimezone(UTC)
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def log(message: str) -> None:
    print(f"[{now():%H:%M:%S}] {message}", flush=True)


# ---------------------------------------------------------------- credentials and Stratus calls

def stratus_env(profile: str, region: str, assume_role: str | None = None) -> dict[str, str]:
    """Temporary keys for the Stratus process only (never printed or written). With assume_role,
    the keys are for that role (the simulated-attacker identity), kept separate from the profile's
    own identity so detonations run under a different principal than benign activity."""
    if assume_role:
        creds = _assume(profile, region, assume_role)
    else:
        out = subprocess.run(
            ["aws", "configure", "export-credentials", "--profile", profile, "--format", "process"],
            capture_output=True, text=True, check=False,
        )
        if out.returncode != 0:
            sys.exit("Could not get credentials. Run `aws login --profile "
                     f"{profile}` and try again.\n{out.stderr.strip()}")
        creds = json.loads(out.stdout)
    env = {k: v for k, v in os.environ.items() if not k.startswith("AWS_")}
    env.update({
        "AWS_ACCESS_KEY_ID": creds["AccessKeyId"],
        "AWS_SECRET_ACCESS_KEY": creds["SecretAccessKey"],
        "AWS_REGION": region,
        "AWS_DEFAULT_REGION": region,
    })
    if creds.get("SessionToken"):
        env["AWS_SESSION_TOKEN"] = creds["SessionToken"]
    if creds.get("Expiration"):
        env["ALERTCHAIN_CREDS_EXPIRE"] = creds["Expiration"]
    return env


def _assume(profile: str, region: str, role_arn: str) -> dict[str, str]:
    import boto3

    sts = boto3.Session(profile_name=profile, region_name=region).client("sts")
    resp = sts.assume_role(RoleArn=role_arn, RoleSessionName="alertchain-stratus",
                           DurationSeconds=3600)
    c = resp["Credentials"]
    return {"AccessKeyId": c["AccessKeyId"], "SecretAccessKey": c["SecretAccessKey"],
            "SessionToken": c["SessionToken"], "Expiration": c["Expiration"].isoformat()}


class Stratus:
    def __init__(self, binary: str, profile: str, region: str, assume_role: str | None = None) -> None:
        self.binary = binary
        self.profile = profile
        self.region = region
        self.assume_role = assume_role
        self._env: dict[str, str] | None = None

    def env(self) -> dict[str, str]:
        expires = (self._env or {}).get("ALERTCHAIN_CREDS_EXPIRE")
        stale = expires and datetime.fromisoformat(expires.replace("Z", "+00:00")) < now() + timedelta(minutes=10)
        if self._env is None or stale:
            self._env = stratus_env(self.profile, self.region, self.assume_role)
        return self._env

    def run(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        log("stratus " + " ".join(args))
        result = subprocess.run([self.binary, *args], env=self.env(), capture_output=True,
                                text=True, check=False)
        if result.stdout.strip():
            print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip(), file=sys.stderr)
            if check:
                raise RuntimeError(f"stratus {' '.join(args)} failed ({result.returncode})")
        return result


# ---------------------------------------------------------------- MITRE mapping from stratus show

def parse_list(text: str) -> dict[str, list[str]]:
    """technique -> MITRE tactics, from the `stratus list` table. (`stratus show` prints no
    MITRE mapping; the tactic column of `stratus list` is the only one Stratus provides.)"""
    tactics: dict[str, list[str]] = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 4 and cells[0].startswith("aws."):
            tactics[cells[0]] = [t.strip() for t in cells[3].split(",") if t.strip()]
    return tactics


def parse_show(text: str) -> dict:
    """Pull the MITRE tactics (and any technique IDs) out of `stratus show` output."""
    tactics: list[str] = []
    capture = False
    for line in text.splitlines():
        stripped = line.strip().lstrip("-*• ").strip()
        if re.match(r"(?i)^(mitre att&ck )?tactics?\s*:?", stripped):
            capture = True
            rest = re.sub(r"(?i)^(mitre att&ck )?tactics?\s*:?", "", stripped).strip()
            if rest:
                tactics += [t.strip() for t in rest.split(",") if t.strip()]
            continue
        if capture:
            if not stripped or stripped.endswith(":"):
                capture = bool(not stripped and not tactics)
                continue
            tactics.append(stripped)
    technique_ids = sorted(set(re.findall(r"\bT\d{4}(?:\.\d{3})?\b", text)))
    return {"mitre_tactics": tactics, "mitre_technique_ids": technique_ids}


# ---------------------------------------------------------------- CloudTrail capture

def lookup(session, region: str, start: datetime, end: datetime) -> list[dict]:
    client = session.client("cloudtrail", region_name=region)
    events = []
    for page in client.get_paginator("lookup_events").paginate(StartTime=start, EndTime=end):
        events.extend(page.get("Events", []))
        time.sleep(0.6)  # lookup-events allows 2 requests per second per region
    for e in events:
        if e.get("EventTime") is not None:
            e["EventTime"] = iso(parse_time(e["EventTime"]))  # always UTC 'Z'
    return events


def record(event: dict) -> dict:
    return json.loads(event["CloudTrailEvent"])


# SDK boilerplate every Stratus detonation makes (not part of any technique's attack).
SDK_PREFLIGHT = {("ec2.amazonaws.com", "DescribeAccountAttributes"),
                 ("sts.amazonaws.com", "GetCallerIdentity")}


def is_detonation(rec: dict, principal_arn: str) -> bool:
    ua = rec.get("userAgent") or ""
    return STRATUS_UA in ua and rec.get("userIdentity", {}).get("arn") == principal_arn


def capture(session, regions: list[str], start: datetime, end: datetime, principal_arn: str,
            wait_minutes: int, poll_seconds: int = 60) -> tuple[list[dict], list[dict]]:
    """Poll until the detonation's events appear and stop changing, or wait_minutes passes.

    Returns (all events in the window from our principal, the subset Stratus made)."""
    deadline = now() + timedelta(minutes=wait_minutes)
    previous = -1
    stable_polls = 0
    while True:
        window = [e for r in regions for e in lookup(session, r, start, end)]
        ours = [e for e in window if record(e).get("userIdentity", {}).get("arn") == principal_arn]
        hits = [e for e in ours if is_detonation(record(e), principal_arn)]
        log(f"  CloudTrail: {len(window)} events in window, {len(ours)} by us, {len(hits)} by Stratus")
        stable_polls = stable_polls + 1 if hits and len(hits) == previous else 0
        previous = len(hits)
        if stable_polls >= 2 or now() >= deadline:
            if not hits:
                log("  No Stratus events found before the deadline; saving the window anyway.")
            return ours, hits
        time.sleep(poll_seconds)


def summarize(label: dict, ours: list[dict], principal_arn: str, sig_start: datetime) -> dict:
    """Split captured events into the attack signature (detonation window) and warmup/setup,
    and fill the label. The attack set is only the stratus-made events at/after sig_start;
    everything earlier is warmup/setup the agent should not treat as the attack."""
    hits = [e for e in ours if is_detonation(record(e), principal_arn)]
    after = [e for e in hits if parse_time(e["EventTime"]) >= sig_start]
    warmup = [e for e in hits if parse_time(e["EventTime"]) < sig_start]
    # Drop SDK preflight (e.g. ec2:DescribeAccountAttributes) from the attack signature: it is
    # boilerplate the SDK emits on every detonation, not the technique's malicious action.
    attack = [e for e in after
              if (record(e)["eventSource"], record(e)["eventName"]) not in SDK_PREFLIGHT]
    label["sdk_preflight_names"] = sorted({f"{record(e)['eventSource']}:{record(e)['eventName']}"
                                           for e in after if e not in attack})
    att = [record(e) for e in attack]
    label.update({
        "attack_event_ids": [r["eventID"] for r in att],
        "attack_event_names": sorted({f"{r['eventSource']}:{r['eventName']}" for r in att}),
        "denied_event_names": sorted({f"{r['eventSource']}:{r['eventName']}:{r['errorCode']}"
                                      for r in att if r.get("errorCode")}),
        "warmup_event_names": sorted({f"{record(e)['eventSource']}:{record(e)['eventName']}"
                                      for e in warmup}),
        "event_counts": {"captured": len(ours), "attack": len(attack), "warmup_or_setup": len(warmup)},
    })
    return label


def relabel(args) -> int:
    """Recompute labels from already-saved captures, no AWS calls. Uses each label's recorded
    detonate_start (minus --signature-back-seconds) as the signature boundary."""
    labels = sorted(STRATUS_DIR.glob("*.label.json"))
    if not labels:
        sys.exit(f"No label files in {STRATUS_DIR}.")
    for path in labels:
        label = json.loads(path.read_text(encoding="utf-8"))
        capture_file = STRATUS_DIR / label.get("captured_file", "")
        if not capture_file.is_file() or "detonate_start" not in label:
            log(f"  skip {path.name}: no capture file or no detonate_start")
            continue
        ours = json.loads(capture_file.read_text(encoding="utf-8"))["Events"]
        det_start = datetime.fromisoformat(label["detonate_start"].replace("Z", "+00:00"))
        sig_start = det_start - timedelta(seconds=args.signature_back_seconds)
        label.setdefault("capture_window", {})["signature_from"] = iso(sig_start)
        summarize(label, ours, label["principal_arn"], sig_start)
        path.write_text(json.dumps(label, indent=2), encoding="utf-8")
        log(f"  {label['technique']}: {label['event_counts']['attack']} attack, "
            f"{label['event_counts']['warmup_or_setup']} warmup/setup; "
            f"attack = {', '.join(label['attack_event_names']) or 'none'}")
    return 0


def dedupe(events: list[dict]) -> list[dict]:
    seen, out = set(), []
    for e in events:
        if e["EventId"] not in seen:
            seen.add(e["EventId"])
            out.append(e)
    return sorted(out, key=lambda e: e["EventTime"])


# ---------------------------------------------------------------- one technique

def run_technique(stratus: Stratus, session, technique: str, args, principal_arn: str,
                  account: str, list_tactics: list[str]) -> dict:
    label: dict = {"technique": technique, "account": account, "region": args.region,
                   "principal_arn": principal_arn, "status": "started"}
    show = stratus.run("show", technique)
    label["stratus_show"] = show.stdout
    label.update(parse_show(show.stdout))
    # The tactic column of `stratus list` is authoritative; show text rarely has one.
    label["mitre_tactics"] = list_tactics or label["mitre_tactics"]
    label["mitre_source"] = "stratus list (tactics); technique IDs are not provided by Stratus"
    try:
        label["warmup_start"] = iso(now())
        stratus.run("warmup", technique)
        label["warmup_end"] = iso(now())

        label["detonate_start"] = iso(now())
        detonation = stratus.run("detonate", technique, check=False)
        label["detonate_end"] = iso(now())
        label["detonate_exit_code"] = detonation.returncode
        label["detonate_stderr"] = detonation.stderr[-4000:]
        if detonation.returncode != 0:
            # An SCP or permission denial still leaves real CloudTrail events (errorCode set);
            # keep them, they are part of the attack.
            log(f"  Detonation failed (exit {detonation.returncode}); capturing what was logged.")

        # Capture the whole chain for context (warmup + detonation), but only the DETONATION
        # window is labeled as the attack. Warmup (CreateTrail, CreateBucket, StartLogging, the
        # SDK's GetBucket*/Describe* preflight) runs seconds before detonate and is setup, not the
        # attack; a wide window would mislabel ~30 benign setup calls as malicious. The split is
        # at detonate_start with no backward margin: warmup and detonate are only ~2s apart, so any
        # look-back re-swallows warmup. AWS event times match the local detonate clock to the
        # second here, so no back-margin is needed; --signature-back-seconds can add one if a run's
        # clocks drift (it risks catching warmup's tail).
        det_start = datetime.fromisoformat(label["detonate_start"].replace("Z", "+00:00"))
        det_end = datetime.fromisoformat(label["detonate_end"].replace("Z", "+00:00"))
        start = datetime.fromisoformat(label["warmup_start"].replace("Z", "+00:00")) - timedelta(seconds=15)
        end = det_end + timedelta(minutes=2)
        sig_start = det_start - timedelta(seconds=args.signature_back_seconds)
        regions = sorted({args.region, GLOBAL_SERVICE_REGION})
        log(f"  Waiting up to {args.wait_minutes} min for CloudTrail ({', '.join(regions)})")
        ours, hits = capture(session, regions, start, end, principal_arn, args.wait_minutes)
        ours = dedupe(ours)
        out = STRATUS_DIR / f"{technique}.json"
        out.write_text(json.dumps({"Events": ours}, indent=2, default=str), encoding="utf-8")
        label["capture_window"] = {"start": iso(start), "end": iso(end), "regions": regions}
        label["captured_file"] = out.name
        summarize(label, ours, principal_arn, sig_start)
        label["status"] = "detonated" if detonation.returncode == 0 else "detonation_failed"
        log(f"  Saved {len(ours)} events ({label['event_counts']['attack']} attack, "
            f"{label['event_counts']['warmup_or_setup']} warmup/setup) "
            f"-> {out.relative_to(STRATUS_DIR.parent.parent)}")
        log(f"  Attack events: {', '.join(label['attack_event_names']) or 'none'}")
    except Exception as exc:  # keep going to cleanup
        label["status"] = "error"
        label["error"] = str(exc)
        log(f"  ERROR: {exc}")
    finally:
        stratus.run("revert", technique, check=False)
        cleaned = stratus.run("cleanup", technique, check=False)
        label["cleanup_exit_code"] = cleaned.returncode
        if cleaned.returncode != 0:
            log(f"  WARNING: cleanup of {technique} failed; rerun with --cleanup-only.")
        (STRATUS_DIR / f"{technique}.label.json").write_text(json.dumps(label, indent=2), encoding="utf-8")
    return label


# ---------------------------------------------------------------- main

def confirm(account: str, principal_arn: str, techniques: list[str], assume_yes: bool) -> None:
    print("\nAbout to DETONATE these attack techniques:")
    for t in techniques:
        print(f"  - {t}")
    print(f"\nAccount:   {account}\nDetonating as: {principal_arn}")
    print("Each technique creates small resources (warmup) and removes them (cleanup).")
    if assume_yes:
        return
    typed = input(f"\nType the account ID ({account}) to continue, anything else to stop: ").strip()
    if typed != account:
        sys.exit("Stopped. Nothing was detonated.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_aws_arguments(parser, require_account=False)  # enforced below for AWS actions only
    parser.add_argument("--only", nargs="+", choices=TECHNIQUES, help="run just these techniques")
    parser.add_argument("--wait-minutes", type=int, default=20,
                        help="max wait for CloudTrail per technique (lookup-events lags ~5-15 min)")
    parser.add_argument("--signature-back-seconds", type=int, default=0,
                        help="seconds before detonate_start still counted as the attack signature; "
                             "0 (default) keeps warmup out, raise only if a run's clocks drift")
    parser.add_argument("--stratus-bin", default=shutil.which("stratus") or str(DEFAULT_STRATUS_BIN),
                        help=f"default: stratus on PATH, else {DEFAULT_STRATUS_BIN}")
    parser.add_argument("--cleanup-only", action="store_true", help="clean up every technique and exit")
    parser.add_argument("--relabel", action="store_true",
                        help="recompute labels from saved data/stratus captures; no AWS calls")
    parser.add_argument("--assume-role", metavar="ROLE_ARN",
                        help="detonate under this role (the simulated-attacker identity from "
                             "scripts/attacker_role.py) instead of the profile's own identity")
    parser.add_argument("--yes", action="store_true", help="skip the typed confirmation")
    args = parser.parse_args(argv)

    if args.relabel:
        return relabel(args)

    require_expected_account(args)
    if not shutil.which(args.stratus_bin) and not Path(args.stratus_bin).is_file():
        sys.exit(f"Stratus not found ({args.stratus_bin}). Install it or pass --stratus-bin.")
    session = aws_session(args)
    identity = session.client("sts").get_caller_identity()
    stratus = Stratus(args.stratus_bin, args.profile, args.region, args.assume_role)
    techniques = list(args.only or TECHNIQUES)

    # Filter captures by whoever actually detonates: the assumed role when --assume-role is set,
    # otherwise the profile's own identity.
    if args.assume_role:
        who = session.client("sts").assume_role(
            RoleArn=args.assume_role, RoleSessionName="alertchain-stratus-probe", DurationSeconds=900)
        principal_arn = who["AssumedRoleUser"]["Arn"].rsplit("/", 1)[0] + "/alertchain-stratus"
    else:
        principal_arn = identity["Arn"]

    if args.cleanup_only:
        for t in TECHNIQUES:
            stratus.run("cleanup", t, check=False)
        stratus.run("status", check=False)
        return 0

    STRATUS_DIR.mkdir(parents=True, exist_ok=True)
    listed = stratus.run("list", "--platform", "aws").stdout
    list_tactics = parse_list(listed)
    missing = [t for t in techniques if t not in list_tactics]
    if missing:
        sys.exit(f"Not in `stratus list`: {missing}. Nothing was detonated.")
    confirm(identity["Account"], principal_arn, techniques, args.yes)

    results = []
    try:
        for technique in techniques:
            log(f"=== {technique}")
            results.append(run_technique(stratus, session, technique, args, principal_arn,
                                         identity["Account"], list_tactics.get(technique, [])))
    except KeyboardInterrupt:
        log("Interrupted; cleaning up every technique.")
        for t in techniques:
            stratus.run("cleanup", t, check=False)
        raise
    finally:
        log("Final `stratus status` (everything should be COLD):")
        stratus.run("status", check=False)

    print("\nSummary")
    for r in results:
        print(f"  {r['technique']:<62} {r['status']:<18} "
              f"{len(r.get('attack_event_ids', []))} attack events, cleanup exit {r.get('cleanup_exit_code')}")
    return 0 if all(r.get("cleanup_exit_code") == 0 for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
