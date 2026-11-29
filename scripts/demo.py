"""Live demo: the agent investigates ONE real captured attack, end to end.

    python scripts/demo.py --expected-account 281466185607
    python scripts/demo.py --expected-account 281466185607 --technique aws.defense-evasion.cloudtrail-stop

Takes a capture from data/stratus/, turns its attack events into the alert(s) the agent would
see (ground-truth label stripped, Stratus markers scrubbed), seeds a benign baseline for the
actor, then runs the REAL agent (Amazon Bedrock) on the highest-severity alert and prints:
the attack, what the agent sees, its step-by-step reasoning, and its verdict -- revealing the
ground truth only at the end. No DynamoDB, Floci or deploy needed.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

from _common import STRATUS_DIR, add_aws_arguments, aws_session

# Reuse the real replay scrubbing so the agent sees exactly what production would.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import replay  # noqa: E402

from agent.runtime import build_evaluation_runtime  # noqa: E402
from domain.investigation import (  # noqa: E402
    InMemoryActorBaselineRepository, InMemorySecurityEventRepository, Investigation)
from ingestion import CloudTrailNormalizer  # noqa: E402
from ingestion.capture import load_records, to_eventbridge_event  # noqa: E402

SEV_ORDER = {"CRITICAL": 3, "HIGH": 2, "MEDIUM": 1, "LOW": 0}
RULE = "-" * 78


def line(title=""):
    print(f"\n{RULE}\n{title}" if title else RULE)


def load_attack_alerts(technique: str):
    label = json.loads((STRATUS_DIR / f"{technique}.label.json").read_text(encoding="utf-8"))
    wanted = set(label["attack_event_ids"])
    norm = CloudTrailNormalizer()
    alerts = []
    for rec in load_records(STRATUS_DIR / label["captured_file"]):
        if rec.get("eventID") not in wanted:
            continue
        clean, _ = replay.scrub(rec)  # strip Stratus markers / neutralise user agent
        alert = norm.normalize(to_eventbridge_event(clean))
        if alert is not None:
            alerts.append(alert)
    return label, alerts


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_aws_arguments(parser)
    parser.add_argument("--technique", default="aws.persistence.iam-create-admin-user")
    parser.add_argument("--model-id", default="us.amazon.nova-micro-v1:0")
    args = parser.parse_args(argv)

    label, alerts = load_attack_alerts(args.technique)
    if not alerts:
        sys.exit(f"No detected attack alerts for {args.technique}. Run scripts/run_stratus.py first.")
    primary = max(alerts, key=lambda a: SEV_ORDER.get(str(a.severity).upper(), 0))

    line(f"TECHNIQUE: {args.technique}   (MITRE: {', '.join(label.get('mitre_tactics', []))})")
    print("Real attack API calls captured from the sandbox detonation:")
    for a in alerts:
        print(f"  - {a.event_name:<22} by {a.principal}  on {a.resource or '-'}  [{a.detection['rule_id']} {a.detection['technique_id']}]")

    line("WHAT THE AGENT SEES (the alert - note: no 'attack'/'malicious' label anywhere)")
    print(json.dumps({"alertId": primary.id, "eventName": primary.event_name,
                      "severity": str(primary.severity), "principal": primary.principal,
                      "resource": primary.resource, "region": primary.region,
                      "detection": primary.detection}, indent=2))

    # Seed in-memory stores: the alerts (related by principal) + a benign baseline for the actor
    # showing only read-only, single-region normal activity, so the attack reads as atypical.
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

    import boto3

    from infra.bedrock import BedrockClient, BedrockSettings

    session = aws_session(args)  # account-guarded; Bedrock uses the same profile
    llm = BedrockClient(BedrockSettings(model_id=args.model_id, region=args.region),
                        runtime_client=session.client("bedrock-runtime"))
    runtime, incidents = build_evaluation_runtime(
        llm, InMemorySecurityEventRepository(alert_dicts, related),
        InMemoryActorBaselineRepository(baseline))

    inv = Investigation(id=f"DEMO-{uuid.uuid4().hex[:8]}", alert_id=primary.id)
    runtime.investigations.save(inv)
    line(f"AGENT INVESTIGATING {primary.id}  (model {args.model_id}) ...")
    runtime.orchestrator.run(inv.id)
    inv = runtime.investigations.get(inv.id)

    for s in inv.steps:
        print(f"\n  step {s.step_no}: {s.thought.strip()[:300]}" if s.thought else f"\n  step {s.step_no}:")
        if s.tool_name:
            print(f"    -> tool: {s.tool_name}({json.dumps(s.tool_input)})")
            summary = (s.tool_output or {}).get("summary") if isinstance(s.tool_output, dict) else None
            if summary:
                print(f"    <- {summary}")

    line("AGENT VERDICT")
    incident = incidents.find_by_investigation(inv.id)
    print(f"  status:          {inv.status}")
    print(f"  incident opened: {'YES -> treated as a real attack' if incident else 'no'}")
    if inv.conclusion:
        c = inv.conclusion
        print(f"  severity/confidence: {c.severity} / {c.confidence}")
        print(f"  summary: {c.summary}")
        if c.attack_chain.stages:
            print("  attack chain:")
            for st in c.attack_chain.stages:
                print(f"    - {st.description}  (evidence: {', '.join(st.evidence_ids)})")

    line("GROUND TRUTH (kept from the agent until now)")
    agreed = bool(incident)  # every demo technique is a real attack
    print(f"  actually: MALICIOUS - {args.technique}")
    print(f"  agent said incident: {'YES' if incident else 'NO'}  ->  {'CORRECT' if agreed else 'MISS'}")
    line()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
