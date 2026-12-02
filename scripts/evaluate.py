"""Run every replayed alert through the agent and score it against the ground-truth labels.

    python scripts/evaluate.py --expected-account ACCOUNT_ID                      # Floci alerts
    python scripts/evaluate.py --expected-account ACCOUNT_ID --endpoint-url ""   # AWS tables
    python scripts/evaluate.py --expected-account ACCOUNT_ID --limit 5

Verdict: the agent's prompt says to call create_incident only for likely malicious activity,
so "incident created" is the MALICIOUS verdict and "no incident" is BENIGN. Escalations
(NEEDS_HUMAN_REVIEW) also count as flagged. Execution failures alone do not earn detection credit.

Reports true-positive rate (attacks caught) and false-positive rate (benign flagged)
separately, then per MITRE tactic. Investigations and incidents from this run are kept in
memory, not written to the shared tables. Ground truth is read from data/labels/ and is
never given to the agent. Per-alert results go to data/eval/<timestamp>.json.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from _common import EVAL_DIR, LABELS_DIR, aws_session

from agent.runtime import build_evaluation_runtime
from domain.investigation import Investigation, InvestigationStatus


def load_truth(path=None) -> list[dict]:
    path = path or LABELS_DIR / "ground_truth.jsonl"
    if not path.is_file():
        sys.exit(f"{path} not found. Run scripts/replay.py first.")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def investigate(runtime, incidents, alert_id: str) -> dict[str, Any]:
    inv = Investigation(id=f"EVAL-{uuid.uuid4().hex[:12]}", alert_id=alert_id)
    runtime.investigations.save(inv)
    try:
        runtime.orchestrator.run(inv.id)
    except Exception as exc:  # scored as FAILED, the run continues
        stored = runtime.investigations.get(inv.id)
        if stored.status is InvestigationStatus.RUNNING:
            stored.fail(f"evaluation error: {type(exc).__name__}: {exc}")
            runtime.investigations.save(stored)
    inv = runtime.investigations.get(inv.id)
    incident = incidents.find_by_investigation(inv.id)
    return {
        "investigation_id": inv.id,
        "status": str(inv.status),
        "status_reason": inv.status_reason,
        "incident_created": incident is not None,
        "conclusion_severity": str(inv.conclusion.severity) if inv.conclusion else None,
        "conclusion_confidence": str(inv.conclusion.confidence) if inv.conclusion else None,
        "summary": inv.conclusion.summary if inv.conclusion else None,
        "tools_used": [s.tool_name for s in inv.steps if s.tool_name],
    }


def rate(num: int, den: int) -> str:
    return f"{num}/{den} = {num / den:.0%}" if den else "n/a (0 alerts)"


def print_incident_summary(events, todo: list[dict]) -> None:
    """Show how the single-event signals correlate into incidents (the enterprise view:
    a lone action is a weak signal; an incident is a sequence across MITRE tactics)."""
    from ingestion.correlation import correlate_alerts

    alerts = [a for a in (events.get_alert(t["alert_id"]) for t in todo) if a]
    incidents = correlate_alerts(alerts)
    correlated = {s["alert_id"] for inc in incidents for s in inc.as_dict()["signals"]}
    isolated = len(alerts) - len(correlated)
    print(f"\nCorrelation: {len(alerts)} signals -> {len(incidents)} incident(s); "
          f"{isolated} isolated signal(s) not escalated into an incident.")
    for inc in incidents:
        d = inc.as_dict()
        print(f"  [{d['severity']:<8} risk {d['risk_score']:>3}] {d['actor']}: "
              f"{' -> '.join(d['tactics'])} ({len(d['signals'])} signals)")


def score(results: list[dict]) -> dict[str, Any]:
    """Two verdict rules: 'incident' (incident created) and 'flagged' (incident or escalation)."""
    report: dict[str, Any] = {}
    for rule in ("incident", "flagged"):
        def positive(r):
            return r["incident_created"] or (rule == "flagged" and r["status"] == InvestigationStatus.NEEDS_HUMAN_REVIEW.value)
        mal = [r for r in results if r["label"] == "malicious"]
        ben = [r for r in results if r["label"] == "benign"]
        tp, fp = sum(map(positive, mal)), sum(map(positive, ben))
        by_tactic: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for r in mal:
            for tactic in r.get("mitre_tactics") or [r.get("rule_tactic") or "unknown"]:
                by_tactic[tactic][0] += positive(r)
                by_tactic[tactic][1] += 1
        fp_by_rule: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for r in ben:
            key = f"{r.get('rule_tactic')} ({r.get('rule_id')})"
            fp_by_rule[key][0] += positive(r)
            fp_by_rule[key][1] += 1
        report[rule] = {"tp": tp, "malicious": len(mal), "fp": fp, "benign": len(ben),
                        "by_tactic": dict(by_tactic), "fp_by_rule": dict(fp_by_rule)}
    return report


def print_report(report: dict, results: list[dict], truth: list[dict]) -> None:
    statuses = defaultdict(int)
    for r in results:
        statuses[r["status"]] += 1
    print(f"\nInvestigated {len(results)} alerts: " + ", ".join(f"{k} {v}" for k, v in sorted(statuses.items())))
    for rule, title in (("incident", "Verdict = incident created"),
                        ("flagged", "Verdict = incident created OR escalated for human review")):
        s = report[rule]
        print(f"\n{title}")
        print(f"  True-positive rate  (attacks caught):  {rate(s['tp'], s['malicious'])}")
        print(f"  False-positive rate (benign flagged):  {rate(s['fp'], s['benign'])}")
        print("  Per MITRE tactic (attacks caught):")
        for tactic, (hit, total) in sorted(s["by_tactic"].items()):
            print(f"    {tactic:<24} {rate(hit, total)}")
        if s["fp_by_rule"]:
            print("  Benign alerts flagged, by detection rule:")
            for key, (hit, total) in sorted(s["fp_by_rule"].items()):
                print(f"    {key:<40} {rate(hit, total)}")
    missed = [t for t in truth if t["label"] == "malicious" and not t.get("detected")]
    if missed:
        names = sorted({t["event_name"] for t in missed})
        print(f"\nNot evaluated: {len(missed)} attack events matched no detection rule "
              f"(detection-layer misses): {', '.join(names)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", default="alertchain")
    parser.add_argument("--region", default="us-east-2")
    parser.add_argument("--expected-account", required=True, help="account used for Bedrock calls")
    parser.add_argument("--endpoint-url", default="http://localhost:4566",
                        help="DynamoDB with the replayed alerts and baselines; '' = real AWS")
    parser.add_argument("--alerts-table", default="alertchain-alerts")
    parser.add_argument("--baselines-table", default="alertchain-baselines")
    parser.add_argument("--model-id", default="us.amazon.nova-micro-v1:0",
                        help="Bedrock model or inference profile; an in-region model ID such as "
                             "amazon.nova-micro-v1:0 avoids cross-Region routing an SCP may block")
    parser.add_argument("--limit", type=int, help="evaluate only the first N alerts of each label")
    parser.add_argument("--sleep", type=float, default=2.0,
                        help="seconds to pause between investigations (avoids Bedrock throttling)")
    parser.add_argument("--price-in", type=float, default=1.0,
                        help="$ per 1M input tokens (estimate; verify on the Bedrock pricing page)")
    parser.add_argument("--price-out", type=float, default=5.0,
                        help="$ per 1M output tokens (estimate; verify on the Bedrock pricing page)")
    args = parser.parse_args(argv)

    import boto3
    from botocore.config import Config

    from infra.bedrock import BedrockClient, BedrockSettings
    from infra.dynamodb import DynamoDBActorBaselineRepository, DynamoDBSecurityEventRepository

    session = aws_session(args)
    if args.endpoint_url:
        dynamodb = boto3.resource("dynamodb", endpoint_url=args.endpoint_url, region_name=args.region,
                                  aws_access_key_id="test", aws_secret_access_key="test")
    else:
        dynamodb = session.resource("dynamodb")

    class CountingBedrock:
        """Wraps bedrock-runtime to tally Converse token usage for a cost estimate."""
        def __init__(self, inner):
            self._inner = inner
            self.in_tokens = self.out_tokens = self.calls = 0

        def converse(self, **kw):
            resp = self._inner.converse(**kw)
            u = resp.get("usage", {})
            self.in_tokens += u.get("inputTokens", 0)
            self.out_tokens += u.get("outputTokens", 0)
            self.calls += 1
            return resp

    # Adaptive retries so Bedrock on-demand throttling (common on sandbox rate limits) is
    # backed off and retried instead of failing the investigation.
    bedrock = session.client("bedrock-runtime",
                             config=Config(retries={"max_attempts": 12, "mode": "adaptive"},
                                           read_timeout=120))
    meter = CountingBedrock(bedrock)
    llm = BedrockClient(BedrockSettings(model_id=args.model_id, region=args.region),
                        runtime_client=meter)
    events_repo = DynamoDBSecurityEventRepository(dynamodb.Table(args.alerts_table))
    runtime, incidents = build_evaluation_runtime(
        llm,
        events_repo,
        DynamoDBActorBaselineRepository(dynamodb.Table(args.baselines_table)),
    )

    truth = load_truth()
    todo = [t for t in truth if t.get("detected")]
    if args.limit:
        todo = ([t for t in todo if t["label"] == "malicious"][: args.limit]
                + [t for t in todo if t["label"] == "benign"][: args.limit])
    print(f"Evaluating {len(todo)} alerts with {args.model_id} ...")
    results = []
    for i, t in enumerate(todo, 1):
        outcome = investigate(runtime, incidents, t["alert_id"])
        results.append({**t, **outcome})
        mark = "INCIDENT" if outcome["incident_created"] else outcome["status"]
        print(f"  [{i}/{len(todo)}] {t['label']:<9} {t['event_name']:<28} -> {mark}", flush=True)
        import time
        time.sleep(args.sleep)  # ease off sandbox Bedrock rate limits between investigations

    report = score(results)
    print_report(report, results, truth)
    print_incident_summary(events_repo, todo)

    cost = meter.in_tokens / 1e6 * args.price_in + meter.out_tokens / 1e6 * args.price_out
    usage = {"bedrock_calls": meter.calls, "input_tokens": meter.in_tokens,
             "output_tokens": meter.out_tokens, "price_in_per_m": args.price_in,
             "price_out_per_m": args.price_out, "estimated_cost_usd": round(cost, 4)}
    print(f"\nCost: {meter.calls} Bedrock calls, {meter.in_tokens:,} input + {meter.out_tokens:,} "
          f"output tokens. Estimated ${cost:.3f} at ${args.price_in}/${args.price_out} per 1M "
          f"in/out (verify current Bedrock pricing).")

    EVAL_DIR.mkdir(parents=True, exist_ok=True)
    out = EVAL_DIR / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}.json"
    out.write_text(json.dumps({"model_id": args.model_id, "report": report, "usage": usage,
                               "results": results}, indent=2, default=str), encoding="utf-8")
    print(f"\nPer-alert results -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
