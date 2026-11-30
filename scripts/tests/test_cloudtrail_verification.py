"""Offline contract tests for the genuine-ingestion verifier. No AWS transports."""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from unittest.mock import Mock
from uuid import NAMESPACE_URL, uuid5

from boto3.dynamodb.types import TypeSerializer

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import verify_cloudtrail_ingestion as verify


def test_selector_coverage():
    assert verify.covers_ssm_reads({"EventSelectors": [{"ReadWriteType": "ReadOnly"}]})
    assert not verify.covers_ssm_reads({"EventSelectors": [{"ReadWriteType": "WriteOnly"}]})
    assert not verify.covers_ssm_reads({"EventSelectors": [{"IncludeManagementEvents": False}]})
    fields = [{"Field": "eventCategory", "Equals": ["Management"]},
              {"Field": "eventSource", "NotEquals": ["kms.amazonaws.com"]}]
    assert verify.covers_ssm_reads({"AdvancedEventSelectors": [{"FieldSelectors": fields}]})
    fields.append({"Field": "readOnly", "Equals": ["false"]})
    assert not verify.covers_ssm_reads({"AdvancedEventSelectors": [{"FieldSelectors": fields}]})


def test_paginated_baseline_and_budget():
    db = Mock()
    db.scan.side_effect = [{"Items": [], "LastEvaluatedKey": {"alertId": {"S": "a"}}},
                           {"Items": [{"alertId": {"S": "b"}}]}]
    assert verify.baseline_ids(db) == {"b"}
    assert all(call.kwargs["ConsistentRead"] for call in db.scan.call_args_list)
    db.scan.side_effect = None
    db.scan.return_value = {"Items": [], "LastEvaluatedKey": {"alertId": {"S": "a"}}}
    with pytest.raises(RuntimeError, match="scan budget"):
        verify.baseline_ids(db)


def test_history_correlation_rejects_nearby_event_and_wrong_caller():
    ct = Mock()
    start = datetime.now(timezone.utc)
    event = dict(requestID="our-request", eventID="our-event", eventSource="ssm.amazonaws.com",
                 eventName="DescribeParameters", awsRegion=verify.REGION, recipientAccountId=verify.ACCOUNT,
                 readOnly=True, userIdentity={"arn": "our-caller"})
    ct.lookup_events.return_value = {"Events": [
        {"EventId": "other-event", "CloudTrailEvent": json.dumps(dict(event, requestID="unrelated"))},
        {"EventId": "our-event", "CloudTrailEvent": json.dumps(event)}]}
    assert verify.recorded_event(ct, start, "our-caller", "our-request") == event
    with pytest.raises(RuntimeError, match="identity"):
        verify.recorded_event(ct, start, "wrong-caller", "our-request")


@pytest.mark.parametrize("corrupt_raw", [False, True])
def test_single_probe_and_two_signed_reads(monkeypatch, corrupt_raw):
    services = {service: Mock() for service in ("sts", "cloudtrail", "events", "dynamodb", "ssm")}
    session = Mock()
    session.client.side_effect = lambda service, **kwargs: services[service]
    monkeypatch.setattr(verify.boto3, "Session", lambda **kwargs: session)
    services["sts"].get_caller_identity.return_value = {"Account": verify.ACCOUNT, "Arn": "caller"}
    ct = services["cloudtrail"]
    ct.get_trail.return_value = {"Trail": {"HomeRegion": verify.REGION}}
    ct.get_trail_status.return_value = {"IsLogging": True}
    ct.get_event_selectors.return_value = {"EventSelectors": [{"ReadWriteType": "ReadOnly"}]}
    eb = services["events"]
    eb.describe_rule.return_value = {"State": "ENABLED_WITH_ALL_CLOUDTRAIL_MANAGEMENT_EVENTS"}
    eb.list_targets_by_rule.return_value = {"Targets": [
        {"Arn": f"arn:aws:lambda:{verify.REGION}:{verify.ACCOUNT}:function:alertchain-backend"}]}
    db = services["dynamodb"]
    db.scan.return_value = {"Items": []}
    services["ssm"].describe_parameters.return_value = {"ResponseMetadata": {"RequestId": "req"}}
    event = dict(requestID="req", eventID="event", eventName="DescribeParameters", eventSource="ssm.amazonaws.com",
                 recipientAccountId=verify.ACCOUNT, awsRegion=verify.REGION, readOnly=True,
                 userIdentity={"arn": "caller"}, eventTime="2026-11-30T16:00:00Z")
    ct.lookup_events.return_value = {"Events": [{"EventId": "event", "CloudTrailEvent": json.dumps(event)}]}
    alert_id = str(uuid5(NAMESPACE_URL, "cloudtrail:event"))
    timestamp = "2026-11-30T16:00:00.000000Z"
    common = dict(eventName="DescribeParameters", status="New", severity="LOW", principal="caller",
                  source="AWS CloudTrail", region=verify.REGION, resource=None)
    row = dict(common, alertId=alert_id, eventTime=timestamp, createdTime=timestamp, rawEvent=event,
               alertCollection="ALERTS", eventTimeAlertId=timestamp + "#" + alert_id,
               detection=dict(rule_id="AC-CA-002", tactic="Discovery", technique_id="T1526", technique="Cloud Service Discovery"))
    db.get_item.return_value = {"Item": {k: TypeSerializer().serialize(v) for k, v in row.items()}}
    get = Mock(side_effect=[dict(common, id=alert_id, occurredAt=timestamp, createdAt=timestamp),
                            {"alertId": alert_id, "rawEvent": {} if corrupt_raw else event}])
    monkeypatch.setattr(verify, "signed_get", get)
    arn = f"arn:aws:cloudtrail:{verify.REGION}:{verify.ACCOUNT}:trail/example"
    if corrupt_raw:
        with pytest.raises(RuntimeError, match="Raw API mismatch"):
            verify.run(arn)
    else:
        verify.run(arn)
    services["ssm"].describe_parameters.assert_called_once()
    assert [call.args[1] for call in get.call_args_list] == ["/alerts/" + alert_id, "/alerts/" + alert_id + "/raw-event"]
