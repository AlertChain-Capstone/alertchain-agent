import copy
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from domain.alerts import Severity
from ingestion import CloudTrailNormalizer
from ingestion.cloudtrail import SELECTED_EVENTS
from ingestion.detections import DETECTIONS, eventbridge_pattern, find_detection

TEMPLATE = Path(__file__).resolve().parents[2] / "template.yaml"
FIXTURES = Path(__file__).parent / "fixtures"


class _CfnLoader(yaml.SafeLoader):
    """SafeLoader that accepts CloudFormation short tags (!Ref, !GetAtt, !Sub...)."""


_CfnLoader.add_multi_constructor("!", lambda loader, suffix, node: None)


def template_resources():
    return yaml.load(TEMPLATE.read_text(encoding="utf-8"), Loader=_CfnLoader)["Resources"]


def _canonical(pattern):
    """$or branches are unordered for EventBridge; compare them as a sorted list."""
    return {**pattern, "$or": sorted(json.dumps(b, sort_keys=True) for b in pattern["$or"])}


def test_eventbridge_rule_selects_exactly_the_cataloged_events():
    rule = template_resources()["SelectedCloudTrailRule"]["Properties"]["EventPattern"]
    assert _canonical(rule) == _canonical(eventbridge_pattern())


def test_every_detection_is_mitre_tagged_with_valid_severity():
    for d in DETECTIONS:
        assert d.rule_id.startswith("AC-")
        assert d.tactic and d.technique
        assert d.technique_id.startswith("T") and d.technique_id[1:5].isdigit()
        assert isinstance(d.severity, Severity)
        assert d.event_source.split(".")[0] == d.source.removeprefix("aws.")


def test_selected_events_mapping_is_derived_from_catalog():
    assert SELECTED_EVENTS == {(d.source, d.event_source, d.event_name): d.severity
                               for d in DETECTIONS}


@pytest.mark.parametrize("fixture", ["cloudtrail_create_access_key.json",
                                     "cloudtrail_stop_logging.json"])
def test_alert_carries_rule_tags_but_nothing_else_new(fixture):
    event = json.loads((FIXTURES / fixture).read_text())
    alert = CloudTrailNormalizer(now=lambda: datetime(2026, 11, 1, tzinfo=UTC)).normalize(event)
    d = find_detection(event["source"], event["detail"]["eventSource"], event["detail"]["eventName"])
    # The detection carries the rule's MITRE tags plus a factual `signal` describing what the
    # request does -- never a verdict about whether it is an attack.
    assert {k: alert.detection[k] for k in ("rule_id", "tactic", "technique_id", "technique")} == {
        "rule_id": d.rule_id, "tactic": d.tactic,
        "technique_id": d.technique_id, "technique": d.technique}
    assert set(alert.detection) == {"rule_id", "tactic", "technique_id", "technique", "signal"}
    assert alert.detection["signal"] and not any(
        word in alert.detection["signal"].lower() for word in ("malicious", "benign", "attack"))
    assert alert.raw_detail == event["detail"]


def test_list_resource_fields_are_joined_and_required_fields_enforced():
    event = json.loads((FIXTURES / "cloudtrail_stop_logging.json").read_text())
    broken = copy.deepcopy(event)
    broken["detail"]["requestParameters"] = {}
    with pytest.raises(ValueError, match="requestParameters.name"):
        CloudTrailNormalizer().normalize(broken)


def test_alert_detection_round_trips_through_dynamodb_item():
    from infra.dynamodb.alerts import DynamoDBAlertRepository, _from_item

    event = json.loads((FIXTURES / "cloudtrail_create_access_key.json").read_text())
    alert = CloudTrailNormalizer().normalize(event)

    class Table:
        def put_item(self, Item, ConditionExpression):  # noqa: N803
            self.item = Item

    table = Table()
    DynamoDBAlertRepository(table).store_if_absent(alert)
    assert table.item["detection"]["technique_id"] == alert.detection["technique_id"]
    assert _from_item(table.item).detection == alert.detection

@pytest.mark.parametrize(("fixture", "field"), [("cloudtrail_stop_logging.json", "name"),
                                              ("cloudtrail_create_access_key.json", "userName")])
def test_legacy_scalar_resource_rejects_a_list(fixture, field):
    event = json.loads((FIXTURES / fixture).read_text())
    event["detail"]["requestParameters"][field] = ["first", "second"]
    with pytest.raises(ValueError, match=field):
        CloudTrailNormalizer().normalize(event)


# --- content-aware severity (the condition layer) -----------------------------------------

def _assess(source, event_source, event_name, params, identity=None):
    d = find_detection(source, event_source, event_name)
    return d.assess(params, identity or {"type": "AssumedRole"})


@pytest.mark.parametrize(("params", "identity", "severity", "signal_contains"), [
    # AttachUserPolicy: admin-grade managed policy escalates HIGH -> CRITICAL.
    ({"userName": "u", "policyArn": "arn:aws:iam::aws:policy/AdministratorAccess"},
     None, Severity.CRITICAL, "privileged policy"),
    ({"userName": "u", "policyArn": "arn:aws:iam::aws:policy/IAMFullAccess"},
     None, Severity.CRITICAL, "privileged policy"),
    ({"userName": "u", "policyArn": "arn:aws:iam::aws:policy/AmazonS3ReadOnlyAccess"},
     None, Severity.HIGH, "Attaches a managed policy"),
])
def test_attach_user_policy_escalates_on_admin_grade_policy(params, identity, severity, signal_contains):
    a = _assess("aws.iam", "iam.amazonaws.com", "AttachUserPolicy", params, identity)
    assert a.severity is severity and signal_contains in a.signal


@pytest.mark.parametrize(("params", "severity"), [
    # Real Stratus shape: createVolumePermission.add.items[].userId = external account.
    ({"snapshotId": "snap-1",
      "createVolumePermission": {"add": {"items": [{"userId": "012345678912"}]}}},
     Severity.CRITICAL),
    ({"snapshotId": "snap-1",
      "createVolumePermission": {"add": {"items": [{"group": "all"}]}}},
     Severity.CRITICAL),
    ({"snapshotId": "snap-1"}, Severity.HIGH),  # attribute change with no sharing -> base
])
def test_snapshot_sharing_escalates(params, severity):
    assert _assess("aws.ec2", "ec2.amazonaws.com", "ModifySnapshotAttribute", params).severity is severity


@pytest.mark.parametrize(("params", "severity"), [
    ({"bucketName": "b", "bucketPolicy": {"Statement": [
        {"Effect": "Allow", "Principal": "*", "Action": "s3:GetObject"}]}}, Severity.CRITICAL),
    ({"bucketName": "b", "bucketPolicy": {"Statement": [
        {"Effect": "Allow", "Principal": {"AWS": "*"}, "Action": "s3:GetObject"}]}}, Severity.CRITICAL),
    # Policy as a JSON string is parsed the same way.
    ({"bucketName": "b", "policy": '{"Statement":[{"Effect":"Allow","Principal":"*"}]}'},
     Severity.CRITICAL),
    # Service principal (the benign CloudTrail setup shape) stays at the base severity.
    ({"bucketName": "b", "bucketPolicy": {"Statement": [
        {"Effect": "Allow", "Principal": {"Service": "cloudtrail.amazonaws.com"}}]}}, Severity.HIGH),
])
def test_bucket_policy_escalates_on_wildcard_principal(params, severity):
    assert _assess("aws.s3", "s3.amazonaws.com", "PutBucketPolicy", params).severity is severity


@pytest.mark.parametrize(("params", "severity"), [
    ({"names": ["/a"], "withDecryption": True}, Severity.HIGH),         # decryption requested
    ({"names": [f"/p{i}" for i in range(5)]}, Severity.HIGH),            # bulk fetch
    ({"names": ["/a", "/b"]}, Severity.MEDIUM),                         # small, no decryption -> base
])
def test_get_parameters_escalates_on_bulk_or_decryption(params, severity):
    assert _assess("aws.ssm", "ssm.amazonaws.com", "GetParameters", params).severity is severity


@pytest.mark.parametrize(("params", "identity", "severity"), [
    ({"userName": "victim"}, {"type": "AssumedRole"}, Severity.HIGH),                    # other user
    ({"userName": "me"}, {"type": "IAMUser", "userName": "me"}, Severity.MEDIUM),        # own key
    ({}, {"type": "IAMUser", "userName": "me"}, Severity.MEDIUM),                        # own key, implicit
])
def test_create_access_key_escalates_for_another_user(params, identity, severity):
    assert _assess("aws.iam", "iam.amazonaws.com", "CreateAccessKey", params, identity).severity is severity
