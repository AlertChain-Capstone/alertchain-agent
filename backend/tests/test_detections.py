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
    assert alert.detection == {"rule_id": d.rule_id, "tactic": d.tactic,
                               "technique_id": d.technique_id, "technique": d.technique}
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
