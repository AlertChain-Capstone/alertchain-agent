"""TEMPORARY (remove before the final demo): build the in-app Evaluation tab's data snapshot.

Runs every labeled Stratus attack capture through the REAL agent (Amazon Bedrock) in memory --
no DynamoDB, Floci or deploy -- and records, per technique, what the agent concluded (its
disposition: TRUE_POSITIVE / FALSE_POSITIVE / BENIGN / INCONCLUSIVE) against the ground truth.
Writes a small UI-shaped JSON that ships with the frontend so the whole team sees the same
reference check in the deployed app.

    python scripts/eval_snapshot.py --expected-account ACCOUNT_ID
    python scripts/eval_snapshot.py --expected-account ACCOUNT_ID --model-id us.amazon.nova-micro-v1:0

Default model is the production Haiku inference profile. Output: src/fa2/evalSnapshot.json.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

from _common import STRATUS_DIR, add_aws_arguments, aws_session

sys.path.insert(0, str(Path(__file__).resolve().parent))
from demo import SEV_ORDER, load_attack_alerts  # noqa: E402

from agent.runtime import build_evaluation_runtime  # noqa: E402
from domain.investigation import (  # noqa: E402
    InMemoryActorBaselineRepository, InMemorySecurityEventRepository, Investigation)

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_PATH = REPO_ROOT / "src" / "fa2" / "evalSnapshot.json"
HAIKU = "us.anthropic.claude-haiku-4-5-20251001-v1:0"


def techniques() -> list[str]:
    return sorted(p.name[: -len(".label.json")] for p in STRATUS_DIR.glob("*.label.json"))


def investigate_technique(technique: str, llm) -> dict:
    label, alerts = load_attack_alerts(technique)
    if not alerts:
        return {"technique": technique, "skipped": "no detected alerts"}
    primary = max(alerts, key=lambda a: SEV_ORDER.get(str(a.severity).upper(), 0))

    # Same in-memory seeding as the demo: the alert(s) related by principal, plus a benign,
    # single-region baseline for the actor so the attack reads as atypical.
    alert_dicts = {a.id: {"alertId": a.id, "title": a.event_name, "eventName": a.event_name,
                          "severity": str(a.severity), "principal": a.principal,
                          "resource": a.resource, "region": a.region,
                          "rawEvent": a.raw_detail, "detection": a.detection} for a in alerts}
    related = {primary.id: [alert_dicts[a.id] for a in alerts if a.id != primary.id]}
    baseline = {primary.principal: {
        "actor": primary.principal, "known_ips": ["10.0.4.12"],
        "typical_actions": ["DescribeInstances", "ListBuckets", "GetObject", "DescribeSnapshots"],
        "action_counts": {"DescribeInstances": 140, "ListBuckets": 86, "GetObject": 512},
        "regions": ["us-east-2"], "event_count": 738, "days_observed": 30,
    }}
    runtime, incidents = build_evaluation_runtime(
        llm, InMemorySecurityEventRepository(alert_dicts, related),
        InMemoryActorBaselineRepository(baseline))

    inv = Investigation(id=f"SNAP-{uuid.uuid4().hex[:8]}", alert_id=primary.id)
    runtime.investigations.save(inv)
    runtime.orchestrator.run(inv.id)
    inv = runtime.investigations.get(inv.id)
    c = inv.conclusion
    disposition = str(c.disposition) if c else None
    return {
        "technique": technique,
        "mitreTactics": label.get("mitre_tactics", []),
        "primaryEvent": primary.event_name,
        "principal": primary.principal,
        "resource": primary.resource,
        "expectedLabel": "Attack",  # every Stratus capture is a real attack
        "agentStatus": str(inv.status),
        "agentDisposition": disposition,
        "agentSeverity": str(c.severity) if c else None,
        "agentConfidence": str(c.confidence) if c else None,
        "incidentOpened": incidents.find_by_investigation(inv.id) is not None,
        # A caught attack = the agent called it a true positive.
        "match": disposition == "TRUE_POSITIVE",
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_aws_arguments(parser)
    parser.add_argument("--model-id", default=HAIKU)
    args = parser.parse_args(argv)

    import time

    from infra.bedrock import BedrockClient, BedrockSettings

    session = aws_session(args)  # account-guarded; Bedrock uses the same profile
    llm = BedrockClient(BedrockSettings(model_id=args.model_id, region=args.region),
                        runtime_client=session.client("bedrock-runtime"))

    names = techniques()
    print(f"Running {len(names)} attack techniques through {args.model_id} ...")
    rows = []
    for i, technique in enumerate(names, 1):
        row = investigate_technique(technique, llm)
        rows.append(row)
        mark = row.get("agentDisposition") or row.get("skipped") or row.get("agentStatus")
        print(f"  [{i}/{len(names)}] {technique:<48} -> {mark}", flush=True)
        time.sleep(2.0)  # ease off sandbox Bedrock rate limits

    scored = [r for r in rows if "skipped" not in r]
    caught = sum(1 for r in scored if r["match"])
    snapshot = {
        "generatedAt": datetime.now(UTC).isoformat(),
        "modelId": args.model_id,
        "totals": {
            "techniques": len(scored),
            "caught": caught,
            "missed": len(scored) - caught,
        },
        "rows": rows,
    }
    OUT_PATH.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    print(f"\nWrote {OUT_PATH.relative_to(REPO_ROOT)}  ({caught}/{len(scored)} caught)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
