import json
from decimal import Decimal

import pytest

from agent.tools import CheckActorBaselineTool
from domain.investigation import ActorBaselineRepository, InMemoryActorBaselineRepository
from infra.dynamodb import DynamoDBActorBaselineRepository
from ingestion.baselines import build_baselines
from ingestion.capture import load_records, records_from_document, to_eventbridge_event


def record(name, *, user="ops-admin", ip="198.51.100.7", region="us-east-2",
           source="s3.amazonaws.com", time="2026-11-20T10:00:00Z", **extra):
    return {
        "eventID": f"id-{name}-{time}",
        "eventName": name,
        "eventSource": source,
        "eventTime": time,
        "awsRegion": region,
        "sourceIPAddress": ip,
        "userIdentity": {"type": "IAMUser", "userName": user,
                         "arn": f"arn:aws:iam::123456789012:user/{user}"},
        **extra,
    }


class FakeTable:
    def __init__(self):
        self.items = {}

    def get_item(self, Key):  # noqa: N803 (boto3 API name)
        item = self.items.get(Key["actor"])
        return {"Item": dict(item)} if item else {}

    def put_item(self, Item):  # noqa: N803
        self.items[Item["actor"]] = dict(Item)


def test_builds_known_ips_actions_regions_per_actor():
    baselines = build_baselines([
        record("ListBuckets", time="2026-11-20T10:00:00Z"),
        record("DescribeInstances", source="ec2.amazonaws.com", ip="198.51.100.8",
               time="2026-11-21T09:00:00Z"),
        record("ListBuckets", region="us-east-1", time="2026-11-19T08:00:00Z"),
        record("GetParameter", user="other", source="ssm.amazonaws.com"),
    ])
    ops = baselines["ops-admin"]
    assert ops["known_ips"] == ["198.51.100.7", "198.51.100.8"]
    assert ops["typical_actions"] == ["DescribeInstances", "ListBuckets"]
    assert ops["regions"] == ["us-east-1", "us-east-2"]
    assert ops["event_sources"] == ["ec2.amazonaws.com", "s3.amazonaws.com"]
    assert ops["event_count"] == 3
    assert ops["action_counts"] == {"DescribeInstances": 1, "ListBuckets": 2}
    assert ops["days_observed"] == 3  # 2026-11-19 .. 2026-11-21 inclusive
    assert ops["first_seen"] == "2026-11-19T08:00:00Z"
    assert ops["last_seen"] == "2026-11-21T09:00:00Z"
    assert baselines["other"]["typical_actions"] == ["GetParameter"]


def test_failed_calls_and_unidentifiable_callers_are_not_normal():
    baselines = build_baselines([
        record("ListBuckets"),
        record("DeleteTrail", errorCode="AccessDenied"),
        {"eventName": "X", "userIdentity": {"type": "Unknown"}},
        {"eventName": "Y"},
    ])
    assert list(baselines) == ["ops-admin"]
    assert baselines["ops-admin"]["typical_actions"] == ["ListBuckets"]


def test_assumed_role_actor_matches_alert_principal_naming():
    identity = {
        "type": "AssumedRole",
        "arn": "arn:aws:sts::123456789012:assumed-role/AccountFullAccessRole/session",
        "sessionContext": {"sessionIssuer": {"userName": "AccountFullAccessRole"}},
    }
    rec = record("ListBuckets")
    rec["userIdentity"] = identity
    assert list(build_baselines([rec])) == ["AccountFullAccessRole"]


@pytest.mark.parametrize("wrap", [
    lambda recs: {"Events": [{"EventId": r["eventID"], "CloudTrailEvent": json.dumps(r)}
                             for r in recs]},
    lambda recs: {"Records": recs},
    lambda recs: recs,
])
def test_capture_files_in_every_saved_form(tmp_path, wrap):
    recs = [record("ListBuckets"), record("GetCallerIdentity", source="sts.amazonaws.com")]
    path = tmp_path / "capture.json"
    path.write_text(json.dumps(wrap(recs)), encoding="utf-8")
    assert load_records(path) == recs


def test_capture_rejects_unknown_documents():
    with pytest.raises(ValueError):
        records_from_document({"something": []})
    with pytest.raises(ValueError):
        records_from_document([{"no": "eventName"}])


def test_eventbridge_wrapper_matches_rule_source_naming():
    event = to_eventbridge_event(record("GetSecretValue", source="secretsmanager.amazonaws.com"))
    assert event["source"] == "aws.secretsmanager"
    assert event["detail-type"] == "AWS API Call via CloudTrail"
    assert event["detail"]["eventName"] == "GetSecretValue"


def test_dynamodb_repository_round_trips_and_converts_decimals():
    table = FakeTable()
    repo = DynamoDBActorBaselineRepository(table)
    assert isinstance(repo, ActorBaselineRepository)
    baseline = build_baselines([record("ListBuckets")])["ops-admin"] | {"first_seen": None}
    repo.put_baseline(baseline)
    assert "first_seen" not in table.items["ops-admin"]
    table.items["ops-admin"]["event_count"] = Decimal("1")
    got = repo.get_baseline("ops-admin")
    assert got["event_count"] == 1 and isinstance(got["event_count"], int)
    assert got["known_ips"] == ["198.51.100.7"]
    assert repo.get_baseline("nobody") is None
    with pytest.raises(ValueError):
        repo.put_baseline({"actor": ""})


def test_check_actor_baseline_returns_real_baseline_data():
    table = FakeTable()
    repo = DynamoDBActorBaselineRepository(table)
    for baseline in build_baselines([record("ListBuckets"), record("CreateAccessKey",
                                     source="iam.amazonaws.com")]).values():
        repo.put_baseline(baseline)
    tool = CheckActorBaselineTool(repo)
    result = tool.execute({"actor": "ops-admin", "source_ip": "203.0.113.9",
                           "event_name": "CreateAccessKey", "region": "ap-south-1"}, context=None)
    assert result.data["baseline_found"] is True
    assert result.data["ip_is_known"] is False
    assert result.data["action_is_typical"] is True
    assert result.data["region_is_known"] is False       # baseline only has us-east-2
    assert result.data["action_count_in_baseline"] == 1
    assert result.data["event_count"] == 2
    assert "NOT known" in result.summary


def test_check_actor_baseline_flags_region_and_untypical_action():
    table = FakeTable()
    repo = DynamoDBActorBaselineRepository(table)
    for baseline in build_baselines([record("ListBuckets"), record("ListBuckets")]).values():
        repo.put_baseline(baseline)
    tool = CheckActorBaselineTool(repo)
    result = tool.execute({"actor": "ops-admin", "region": "us-east-2",
                           "event_name": "ModifySnapshotAttribute"}, context=None)
    assert result.data["region_is_known"] is True
    assert result.data["action_is_typical"] is False
    assert result.data["action_count_in_baseline"] == 0
    assert "never seen in baseline" in result.summary


def test_check_actor_baseline_absent_actor_is_a_signal():
    tool = CheckActorBaselineTool(DynamoDBActorBaselineRepository(FakeTable()))
    result = tool.execute({"actor": "ghost"}, context=None)
    assert result.data["baseline_found"] is False
    assert "never seen" in result.summary


class FakeResource:
    def __init__(self):
        self.requested = []

    def Table(self, name):  # noqa: N802 (boto3 API name)
        self.requested.append(name)
        return FakeTable()


ENV = {"ALERTS_TABLE_NAME": "a", "INVESTIGATIONS_TABLE_NAME": "i",
       "EVIDENCE_TABLE_NAME": "e", "INCIDENTS_TABLE_NAME": "n"}


def _baseline_repo(runtime):
    tool = next(t for t in runtime.orchestrator._registry.tools
                if t.name == "check_actor_baseline")
    return tool._baselines


def test_runtime_uses_dynamodb_baselines_when_table_configured():
    from agent.runtime import build_dynamodb_runtime

    resource = FakeResource()
    runtime = build_dynamodb_runtime(llm=object(), dynamodb=resource,
                                     env=ENV | {"BASELINES_TABLE_NAME": "b"})
    assert "b" in resource.requested
    assert isinstance(_baseline_repo(runtime), DynamoDBActorBaselineRepository)


def test_runtime_keeps_empty_baselines_for_older_stacks():
    from agent.runtime import build_dynamodb_runtime

    runtime = build_dynamodb_runtime(llm=object(), dynamodb=FakeResource(), env=ENV)
    assert isinstance(_baseline_repo(runtime), InMemoryActorBaselineRepository)
