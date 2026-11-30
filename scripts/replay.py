"""Replay captured CloudTrail events through our ingestion so they become alerts in DynamoDB.

    python scripts/replay.py --dry-run                    # show what would happen
    python scripts/replay.py                              # local Floci DynamoDB
    python scripts/replay.py --endpoint-url "" --expected-account ACCOUNT_ID   # real AWS

Attack events: records listed in data/stratus/<technique>.label.json `attack_event_ids`.
Benign events: every record in data/benign/*.json.
Each record goes through CloudTrailNormalizer (the same code the Lambda runs) and, if a
detection rule matches, is stored with DynamoDBAlertRepository.

Ground truth is written ONLY to data/labels/ground_truth.jsonl (keyed by alert ID), never to
the alert. Before ingestion, anything that would give the label away is scrubbed from the
record the agent sees: the Stratus user-agent marker and resource names containing
"stratus-red-team". By default every replayed event (attack and benign) gets the same neutral
userAgent, so the SDK (Go vs Python) does not reveal the label either.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from _common import (BENIGN_DIR, LABELS_DIR, STRATUS_DIR, add_dynamodb_arguments,
                     check_dynamodb_target, dynamodb_resource)

from ingestion import CloudTrailNormalizer
from ingestion.capture import load_records, to_eventbridge_event

NEUTRAL_USER_AGENT = "aws-cli/2.22.0 md/awscrt#0.23.4 ua/2.1 os/linux#6.1 md/arch#x86_64 lang/python#3.12.6"
MARKER = re.compile(r"stratus[-_ ]?red[-_ ]?team|alertchain[-_]benign", re.IGNORECASE)
UA_MARKERS = re.compile(r"\s*(stratus[-_]red[-_]team[^\s]*|alertchain-benign[^\s]*)", re.IGNORECASE)
NEVER_SCRUB = {"eventID", "requestID", "eventTime", "recipientAccountId", "sharedEventID"}


def scrub_strings(value: Any, path: str, changes: list[str]) -> Any:
    if isinstance(value, str):
        new = MARKER.sub("svc", value)
        if new != value:
            changes.append(path)
        return new
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            clean_key = MARKER.sub("svc", key)
            if clean_key in result:
                raise ValueError(f"marker removal would merge fields at {path}")
            if clean_key != key:
                changes.append(f"{path}.{key}")
            if key in NEVER_SCRUB and isinstance(item, str) and MARKER.search(item):
                raise ValueError(f"label marker in protected field {key}")
            result[clean_key] = scrub_strings(item, f"{path}.{key}", changes)
        return result
    if isinstance(value, list):
        return [scrub_strings(v, f"{path}[{i}]", changes) for i, v in enumerate(value)]
    return value


def scrub(rec: dict[str, Any], ua_mode: str = "neutral") -> tuple[dict[str, Any], list[str]]:
    """Return a copy with label-revealing content removed, and the list of changed fields."""
    changes: list[str] = []
    # Replay metadata belongs to the separate answer key, even for annotated input.
    annotations = {"label", "ground_truth", "attack_event_ids", "benign_twin_of", "technique",
                   "mitre_tactics", "mitre_technique_ids", "source_file", "detected", "rule_tactic"}
    out = {k: copy.deepcopy(v) for k, v in rec.items() if k not in annotations}
    changes.extend(sorted(annotations.intersection(rec)))
    ua = out.get("userAgent")
    if isinstance(ua, str):
        if ua_mode == "neutral" and "amazonaws.com" not in ua and ua != "AWS Internal":
            # Calls made by AWS services on our behalf keep their service user agent.
            out["userAgent"] = NEUTRAL_USER_AGENT
        else:
            out["userAgent"] = MARKER.sub("svc", UA_MARKERS.sub("", ua)).strip() or NEUTRAL_USER_AGENT
        if out["userAgent"] != ua:
            changes.append("userAgent")
    rest = {k: v for k, v in out.items() if k != "userAgent"}
    rest = scrub_strings(rest, "", changes)
    rest["userAgent"] = out.get("userAgent")
    if rest["userAgent"] is None:
        rest.pop("userAgent")
    return rest, changes


def attack_records() -> list[tuple[dict, dict]]:
    """(record, ground-truth fields) for every Stratus attack event."""
    rows = []
    for label_path in sorted(STRATUS_DIR.glob("*.label.json")):
        label = json.loads(label_path.read_text(encoding="utf-8"))
        capture = STRATUS_DIR / label.get("captured_file", "")
        if not capture.is_file():
            print(f"  skip {label_path.name}: no capture file")
            continue
        wanted = set(label.get("attack_event_ids", []))
        for rec in load_records(capture):
            if rec.get("eventID") in wanted:
                rows.append((rec, {
                    "label": "malicious",
                    "technique": label["technique"],
                    "mitre_tactics": label.get("mitre_tactics", []),
                    "mitre_technique_ids": label.get("mitre_technique_ids", []),
                    "source_file": f"stratus/{capture.name}",
                }))
    return rows


def benign_records() -> list[tuple[dict, dict]]:
    rows = []
    for path in sorted(BENIGN_DIR.glob("*.json")):
        if path.name.endswith(".meta.json") or path.name == "fixtures.json":
            continue  # fixtures.json is config, not a capture
        meta_path = path.with_suffix(".meta.json")
        twins = json.loads(meta_path.read_text(encoding="utf-8")).get("twin_event_ids", {}) \
            if meta_path.is_file() else {}
        for rec in load_records(path):
            rows.append((rec, {
                "label": "benign",
                "benign_twin_of": twins.get(rec.get("eventID")),
                "source_file": f"benign/{path.name}",
            }))
    return rows


def replay(rows, normalizer: CloudTrailNormalizer, store, ua_mode: str) -> tuple[list[dict], Counter]:
    truth: list[dict] = []
    stats: Counter = Counter()
    for rec, gt in rows:
        key = gt["label"]
        try:
            clean, changes = scrub(rec, ua_mode)
            alert = normalizer.normalize(to_eventbridge_event(clean))
        except ValueError as exc:
            # A malformed selected event (e.g. a denied call with no requestParameters) should
            # not abort the whole replay; record it as an ingestion error and move on.
            stats[f"{key}:ingest_error"] += 1
            truth.append({"alert_id": None, "event_id": rec.get("eventID"), "detected": False,
                          "event_name": rec.get("eventName"), "ingest_error": str(exc), **gt})
            continue
        if alert is None:
            stats[f"{key}:not_detected"] += 1
            truth.append({"alert_id": None, "event_id": rec.get("eventID"), "detected": False,
                          "event_name": rec.get("eventName"), **gt})
            continue
        inserted = store(alert) if store else True
        stats[f"{key}:{'alert' if inserted else 'duplicate'}"] += 1
        truth.append({
            "alert_id": alert.id, "event_id": rec.get("eventID"), "detected": True,
            "event_name": alert.event_name, "rule_id": alert.detection["rule_id"],
            "rule_tactic": alert.detection["tactic"], "rule_technique_id": alert.detection["technique_id"],
            "principal": alert.principal, "scrubbed_fields": changes, **gt,
        })
    return truth, stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--table", default="alertchain-alerts")
    parser.add_argument("--dry-run", action="store_true", help="normalize and label, store nothing")
    parser.add_argument("--ua-mode", choices=("neutral", "strip-marker"), default="neutral",
                        help="neutral: same userAgent on every replayed call (default); "
                             "strip-marker: keep the real SDK user agent minus the marker")
    parser.add_argument("--attacks-only", action="store_true")
    add_dynamodb_arguments(parser)
    args = parser.parse_args(argv)

    rows = attack_records() + ([] if args.attacks_only else benign_records())
    if not rows:
        sys.exit("Nothing to replay. Run scripts/run_stratus.py and/or scripts/benign_activity.py first.")

    store = None
    if not args.dry_run:
        check_dynamodb_target(args)
        from infra.dynamodb import DynamoDBAlertRepository

        store = DynamoDBAlertRepository(dynamodb_resource(args).Table(args.table)).store_if_absent

    truth, stats = replay(rows, CloudTrailNormalizer(), store, args.ua_mode)
    LABELS_DIR.mkdir(parents=True, exist_ok=True)
    out = LABELS_DIR / "ground_truth.jsonl"
    out.write_text("".join(json.dumps(t, sort_keys=True) + "\n" for t in truth), encoding="utf-8")
    (LABELS_DIR / "ground_truth.meta.json").write_text(json.dumps({
        "written": datetime.now(UTC).isoformat(), "ua_mode": args.ua_mode,
        "table": None if args.dry_run else args.table,
        "endpoint_url": args.endpoint_url or "aws", "stats": dict(stats),
    }, indent=2), encoding="utf-8")

    print(f"{len(rows)} records replayed{' (dry run, nothing stored)' if args.dry_run else ''}")
    for k, v in sorted(stats.items()):
        print(f"  {k:<28} {v}")
    missed = sorted({t["event_name"] for t in truth if t["label"] == "malicious" and not t["detected"]})
    if missed:
        print(f"Attack events with no detection rule (detection-layer misses): {', '.join(missed)}")
    print(f"Ground truth -> {out} (kept apart from the alerts table)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
