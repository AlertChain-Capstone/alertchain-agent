"""Offline tests for scripts/replay.py, evaluate.py, run_stratus.py and load_baselines.py:
capture files -> scrubbed alerts + separate labels -> agent (scripted fake model) -> scores."""

import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import evaluate  # noqa: E402
import export_sequence_history  # noqa: E402
import load_baselines  # noqa: E402
import replay  # noqa: E402
import run_stratus  # noqa: E402
from agent.runtime import build_evaluation_runtime  # noqa: E402
from domain.investigation import InMemoryActorBaselineRepository, InMemorySecurityEventRepository  # noqa: E402
from infra.bedrock import BedrockClient, BedrockSettings  # noqa: E402
from tests.support import FakeBedrockRuntime, final_response, tool_use_response  # noqa: E402

ROLE_ARN = "arn:aws:sts::111122223333:assumed-role/AccountFullAccessRole/session-1"


def ct_record(event_id, name, source, params, ua, ip="198.51.100.7", error=None):
    rec = {
        "eventVersion": "1.09", "eventID": event_id, "eventName": name, "eventSource": source,
        "eventTime": "2026-11-29T15:00:00Z", "awsRegion": "us-east-2", "sourceIPAddress": ip,
        "userAgent": ua, "requestParameters": params, "recipientAccountId": "111122223333",
        "userIdentity": {"type": "AssumedRole", "arn": ROLE_ARN,
                         "sessionContext": {"sessionIssuer": {"userName": "AccountFullAccessRole"}}},
    }
    if error:
        rec["errorCode"] = error
    return rec


def lookup_doc(records):
    return {"Events": [{"EventId": r["eventID"], "EventName": r["eventName"],
                        "CloudTrailEvent": json.dumps(r)} for r in records]}


def test_sequence_export_keeps_capture_labels_and_only_the_fields_needed_for_matching(data_dirs):
    rows, _ = export_sequence_history.build_history(replay.attack_records() + replay.benign_records())
    assert {row["label"] for row in rows} == {"malicious", "benign"}
    attack = next(row for row in rows if row["label"] == "malicious")
    assert [e["eventName"] for e in attack["events"]] == ["StopLogging"]
    for row in rows:
        for event in row["events"]:
            assert set(event) == {"id", "eventName", "principal", "eventTime"}
            assert event["principal"].startswith("Actor ")


def test_sequence_export_rejects_overlapping_recordings(data_dirs):
    event, truth = replay.attack_records()[0]
    with pytest.raises(ValueError, match="Overlapping captures"):
        export_sequence_history.build_history([(event, truth), (event, {**truth, "source_file": "copy"})])


@pytest.fixture
def data_dirs(tmp_path, monkeypatch):
    stratus, benign, labels = tmp_path / "stratus", tmp_path / "benign", tmp_path / "labels"
    for d in (stratus, benign, labels):
        d.mkdir()
    for module in (replay, load_baselines):
        monkeypatch.setattr(module, "STRATUS_DIR", stratus, raising=False)
        monkeypatch.setattr(module, "BENIGN_DIR", benign, raising=False)
    monkeypatch.setattr(replay, "LABELS_DIR", labels)
    monkeypatch.setattr(evaluate, "LABELS_DIR", labels)

    attack = ct_record("e1a7-0001", "StopLogging", "cloudtrail.amazonaws.com",
                       {"name": "stratus-red-team-cloudtrail-trail-abc"},
                       "aws-sdk-go-v2/1.30.0 os/windows lang/go#1.22 stratus-red-team_0f9e1d")
    noise = ct_record("e1a7-0002", "DescribeTrails", "cloudtrail.amazonaws.com", {},
                      "aws-sdk-go-v2/1.30.0 os/windows")
    (stratus / "aws.defense-evasion.cloudtrail-stop.json").write_text(json.dumps(lookup_doc([attack, noise])))
    (stratus / "aws.defense-evasion.cloudtrail-stop.label.json").write_text(json.dumps({
        "technique": "aws.defense-evasion.cloudtrail-stop",
        "captured_file": "aws.defense-evasion.cloudtrail-stop.json",
        "attack_event_ids": ["e1a7-0001"],
        "mitre_tactics": ["Defense Evasion"], "mitre_technique_ids": ["T1562.008"],
    }))
    twin = ct_record("e1a7-0003", "CreateAccessKey", "iam.amazonaws.com",
                     {"userName": "ops-reporting-svc"}, "Boto3/1.35.0 Python/3.12 alertchain-benign")
    normal = ct_record("e1a7-0004", "ListBuckets", "s3.amazonaws.com", {},
                       "Boto3/1.35.0 Python/3.12 alertchain-benign")
    (benign / "20261129T150000Z.json").write_text(json.dumps(lookup_doc([twin, normal])))
    (benign / "20261129T150000Z.meta.json").write_text(json.dumps(
        {"twin_event_ids": {"e1a7-0003": "aws.persistence.iam-backdoor-user"}}))
    return tmp_path


def replay_all():
    stored = []
    rows = replay.attack_records() + replay.benign_records()
    truth, stats = replay.replay(rows, replay.CloudTrailNormalizer(),
                                 lambda a: stored.append(a) or True, "neutral")
    return stored, truth, stats


def test_replay_creates_alerts_and_keeps_labels_out_of_them(data_dirs):
    stored, truth, stats = replay_all()
    assert {a.event_name for a in stored} == {"StopLogging", "CreateAccessKey"}
    assert stats["malicious:alert"] == 1 and stats["benign:alert"] == 1
    assert stats["benign:not_detected"] == 1  # ListBuckets is not a detection
    for alert in stored:
        visible = json.dumps(alert.raw_detail).lower() + json.dumps(alert.detection).lower()
        assert "stratus" not in visible and "alertchain-benign" not in visible
        assert "malicious" not in visible and "benign" not in visible
    assert len({a.raw_detail["userAgent"] for a in stored}) == 1  # SDK no longer tells them apart
    attack = next(a for a in stored if a.event_name == "StopLogging")
    assert attack.resource == "svc-cloudtrail-trail-abc"
    by_alert = {t["alert_id"]: t for t in truth if t["alert_id"]}
    assert by_alert[attack.id]["label"] == "malicious"
    assert by_alert[attack.id]["mitre_tactics"] == ["Defense Evasion"]
    assert sorted(by_alert[attack.id]["scrubbed_fields"]) == [".requestParameters.name", "userAgent"]
    twin = next(t for t in truth if t["event_id"] == "e1a7-0003")
    assert twin["label"] == "benign"
    assert twin["benign_twin_of"] == "aws.persistence.iam-backdoor-user"
    assert "e1a7-0002" not in {t["event_id"] for t in truth}  # only labeled attack events


def test_scrub_keeps_ids_and_service_user_agents():
    rec = ct_record("ev-1", "X", "s3.amazonaws.com", {"bucketName": "stratus-red-team-b"}, "AWS Internal")
    clean, changes = replay.scrub(rec)
    assert clean["eventID"] == "ev-1" and clean["userAgent"] == "AWS Internal"
    assert clean["requestParameters"]["bucketName"] == "svc-b"
    clean, _ = replay.scrub(rec | {"userAgent": "aws-sdk-go stratus-red-team_ab"}, "strip-marker")
    assert clean["userAgent"] == "aws-sdk-go"


def test_baseline_loader_refuses_attack_captures(data_dirs):
    with pytest.raises(SystemExit, match="benign activity only"):
        load_baselines.benign_files([str(data_dirs / "stratus" / "aws.defense-evasion.cloudtrail-stop.json")])
    (data_dirs / "benign" / "fixtures.json").write_text("{}")
    files = load_baselines.benign_files([])
    assert [f.name for f in files] == ["20261129T150000Z.json"]  # no meta/fixture files
    baselines = load_baselines.build_baselines(
        [r for f in files for r in load_baselines.load_records(f)])
    assert baselines["AccountFullAccessRole"]["typical_actions"] == ["CreateAccessKey", "ListBuckets"]


def scripted_model(fake_holder):
    """Calls get_related_events, then opens an incident only for StopLogging alerts."""
    def respond(index):
        fake = fake_holder[0]
        messages = fake.requests[-1]["messages"]
        alert_id = json.dumps(messages[0]).split('alert \\"')[1].split('\\"')[0]
        results = [c["toolResult"]["content"][0]["json"] for m in messages
                   for c in m["content"] if "toolResult" in c]
        if not results:
            return tool_use_response("get_related_events", {"alert_id": alert_id}, "tu-1")
        evidence = [r["evidence_id"] for r in results if "evidence_id" in r]
        alert = results[0]["result"]["alert"]
        if alert["eventName"] == "StopLogging" and len(results) == 1:
            return tool_use_response("create_incident", {
                "title": "Logging stopped", "severity": "HIGH",
                "summary": "CloudTrail logging was stopped", "evidence_ids": evidence}, "tu-2")
        return final_response(json.dumps({
            "summary": "done", "severity": "HIGH" if alert["eventName"] == "StopLogging" else "LOW",
            "confidence": "MEDIUM", "attack_chain": [], "evidence_ids": evidence}))
    return respond


def test_evaluate_scores_tpr_fpr_and_tactics_from_separate_labels(data_dirs):
    stored, truth, _ = replay_all()
    labels = data_dirs / "labels" / "ground_truth.jsonl"
    labels.write_text("".join(json.dumps(t) + "\n" for t in truth))

    from infra.dynamodb.alerts import DynamoDBAlertRepository  # noqa: F401 (shape reference)
    alerts = {a.id: {"alertId": a.id, "eventName": a.event_name, "principal": a.principal,
                     "rawEvent": a.raw_detail, "detection": a.detection} for a in stored}
    holder = []
    fake = FakeBedrockRuntime(scripted_model(holder))
    holder.append(fake)
    llm = BedrockClient(BedrockSettings(), runtime_client=fake)
    runtime, incidents = build_evaluation_runtime(
        llm, InMemorySecurityEventRepository(alerts, {}), InMemoryActorBaselineRepository())

    results = [{**t, **evaluate.investigate(runtime, incidents, t["alert_id"])}
               for t in evaluate.load_truth(labels) if t["detected"]]
    report = evaluate.score(results)
    assert report["incident"]["tp"] == 1 and report["incident"]["malicious"] == 1
    assert report["incident"]["fp"] == 0 and report["incident"]["benign"] == 1
    assert report["incident"]["by_tactic"] == {"Defense Evasion": [1, 1]}
    # The model never saw a label: no request mentions malicious/benign/stratus.
    sent = json.dumps(fake.requests).lower()
    assert "stratus" not in sent and "malicious\"" not in sent and "ground_truth" not in sent
    evaluate.print_report(report, results, truth)


def test_stratus_list_table_gives_tactics():
    table = (
        "| TECHNIQUE ID | NAME | PLATFORM | MITRE ATT&CK TACTIC |\n"
        "|---|---|---|---|\n"
        "| aws.defense-evasion.cloudtrail-stop                         | Stop CloudTrail Trail"
        "                                                       | AWS      | Defense Evasion      |\n"
        "| aws.persistence.iam-backdoor-user | Create an Access Key | AWS | Persistence, Privilege Escalation |\n"
    )
    assert run_stratus.parse_list(table) == {
        "aws.defense-evasion.cloudtrail-stop": ["Defense Evasion"],
        "aws.persistence.iam-backdoor-user": ["Persistence", "Privilege Escalation"],
    }


def test_summarize_splits_detonation_from_warmup_across_timezones():
    from datetime import datetime, timezone

    role = ROLE_ARN
    ua = "stratus-red-team_abc"
    # Warmup events just before the boundary, in LOCAL offset time (as boto3 may return them);
    # the detonation (StopLogging) is after it, also in local offset. All by the attacker role.
    def ev(eid, name, src, t_local):
        return {"EventId": eid, "EventTime": t_local,
                "CloudTrailEvent": json.dumps(
                    {"eventID": eid, "eventName": name, "eventSource": src, "eventTime": t_local,
                     "userAgent": ua, "userIdentity": {"arn": role}})}
    ours = [
        ev("w1", "CreateTrail", "cloudtrail.amazonaws.com", "2026-11-29T11:49:09-05:00"),
        ev("w2", "StartLogging", "cloudtrail.amazonaws.com", "2026-11-29T11:49:10-05:00"),
        ev("a1", "StopLogging", "cloudtrail.amazonaws.com", "2026-11-29T11:49:13-05:00"),
        # A different principal with the same UA is never counted as our detonation.
        {"EventId": "x", "EventTime": "2026-11-29T11:49:13-05:00", "CloudTrailEvent": json.dumps(
            {"eventID": "x", "eventName": "StopLogging", "eventSource": "cloudtrail.amazonaws.com",
             "userAgent": ua, "userIdentity": {"arn": role + "-other"}})},
    ]
    sig_start = datetime(2026, 11, 29, 16, 49, 11, tzinfo=timezone.utc)  # == 11:49:11-05:00
    label = {}
    run_stratus.summarize(label, ours, role, sig_start)
    assert label["attack_event_names"] == ["cloudtrail.amazonaws.com:StopLogging"]
    assert label["attack_event_ids"] == ["a1"]
    assert label["warmup_event_names"] == ["cloudtrail.amazonaws.com:CreateTrail",
                                           "cloudtrail.amazonaws.com:StartLogging"]
    assert label["event_counts"] == {"captured": 4, "attack": 1, "warmup_or_setup": 2}


def test_stratus_show_parsing_and_detonation_filter():
    show = ("Stop a CloudTrail Trail\n\nPlatform: AWS\n\nMITRE ATT&CK Tactics\n"
            "  - Defense Evasion\n\nDescription:\nStops a trail. T1562.008\n")
    parsed = run_stratus.parse_show(show)
    assert parsed["mitre_tactics"] == ["Defense Evasion"]
    assert parsed["mitre_technique_ids"] == ["T1562.008"]
    hit = {"userAgent": "aws-sdk-go-v2 stratus-red-team_1", "userIdentity": {"arn": ROLE_ARN}}
    assert run_stratus.is_detonation(hit, ROLE_ARN)
    assert not run_stratus.is_detonation(hit | {"userAgent": "aws-cli"}, ROLE_ARN)
    assert not run_stratus.is_detonation(hit, ROLE_ARN + "-other")

def test_replay_scrubs_markers_in_nested_tag_names_and_values():
    record = {"label": "malicious", "mitre_tactics": ["hidden"],
              "requestParameters": {"tags": {"StratusRedTeam": "alertchain-benign"}}}
    clean, _ = replay.scrub(record)
    assert clean == {"requestParameters": {"tags": {"svc": "svc"}}}
    assert "StratusRedTeam" in record["requestParameters"]["tags"]

def test_evaluation_failure_alone_does_not_count_as_detection():
    rows = [{"label": "malicious", "incident_created": False, "status": status}
            for status in ("FAILED", "NEEDS_HUMAN_REVIEW")]
    report = evaluate.score(rows)
    assert report["flagged"]["tp"] == 1
    assert report["incident"]["tp"] == 0
