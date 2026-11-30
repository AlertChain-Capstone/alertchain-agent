"""Run once, after the logging trail and read-management rule change are approved and active."""

import argparse
from datetime import datetime, timezone
from http.client import HTTPSConnection
import json
import os
import time
from uuid import NAMESPACE_URL, uuid4, uuid5

import boto3
from boto3.dynamodb.types import TypeDeserializer
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.config import Config

ACCOUNT = "281466185607"
REGION = "us-east-2"
API = "d0495uwdyh"
TABLE = "alertchain-alerts"
RULE = "alertchain-sandbox-SelectedCloudTrailRule-4CFxyuJMdBaq"
CONFIG = Config(connect_timeout=4, read_timeout=10, retries={"total_max_attempts": 1})


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def covers_ssm_reads(selectors):
    for selector in selectors.get("EventSelectors", []):
        if (selector.get("IncludeManagementEvents", True)
                and selector.get("ReadWriteType", "All") in {"All", "ReadOnly"}
                and "ssm.amazonaws.com" not in selector.get("ExcludeManagementEventSources", [])):
            return True
    # Trail management selectors support eventCategory, readOnly and source exclusions.
    for selector in selectors.get("AdvancedEventSelectors", []):
        fields = selector["FieldSelectors"]
        if ({"Field": "eventCategory", "Equals": ["Management"]} in fields
                and all(f == {"Field": "eventCategory", "Equals": ["Management"]}
                        or f == {"Field": "readOnly", "Equals": ["true"]}
                        or (f["Field"] == "eventSource" and set(f) == {"Field", "NotEquals"}
                            and "ssm.amazonaws.com" not in f["NotEquals"]) for f in fields)):
            return True
    return False


def baseline_ids(ddb):
    # AWS assigns the CloudTrail eventID after the call. Capture keys first.
    ids = set()
    args = {}
    for _ in range(20):
        page = ddb.scan(TableName=TABLE, ConsistentRead=True, ProjectionExpression="alertId",
                        Limit=100, **args)
        ids.update(item["alertId"]["S"] for item in page["Items"])
        if not page.get("LastEvaluatedKey"):
            return ids
        args["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    raise RuntimeError("Baseline exceeded the sandbox scan budget; SSM call skipped")


def recorded_event(trail, start, caller, request_id):
    deadline = time.monotonic() + 15 * 60
    while time.monotonic() < deadline:
        token = {}
        for _ in range(10):
            if time.monotonic() >= deadline:
                break
            page = trail.lookup_events(
                LookupAttributes=[{"AttributeKey": "EventName", "AttributeValue": "DescribeParameters"}],
                StartTime=start, MaxResults=50, **token)
            for entry in page["Events"]:
                event = json.loads(entry["CloudTrailEvent"])
                if event.get("requestID") == request_id:
                    require(event["eventID"] == entry["EventId"] and event["eventSource"] == "ssm.amazonaws.com"
                            and event["eventName"] == "DescribeParameters" and event["awsRegion"] == REGION
                            and event["recipientAccountId"] == ACCOUNT and event.get("readOnly") is True
                            and event["userIdentity"]["arn"] == caller, "CloudTrail identity or event mismatch")
                    return event
            if not page.get("NextToken"):
                break
            token = {"NextToken": page["NextToken"]}
            time.sleep(1)
        time.sleep(10)
    raise RuntimeError("No correlated CloudTrail record within 15 minutes; delivery unverified")


def signed_get(session, path):
    host = f"{API}.execute-api.{REGION}.amazonaws.com"
    request = AWSRequest(method="GET", url=f"https://{host}{path}")
    SigV4Auth(session.get_credentials().get_frozen_credentials(), "execute-api", REGION).add_auth(request)
    conn = HTTPSConnection(host, timeout=10)
    try:
        conn.request("GET", path, headers=dict(request.headers))
        response = conn.getresponse()
        require(response.status == 200, f"Signed GET {path} returned {response.status}")
        return json.loads(response.read())
    finally:
        conn.close()


def run(trail_arn):
    os.environ["AWS_IGNORE_CONFIGURED_ENDPOINT_URLS"] = "true"
    session = boto3.Session(profile_name="alertchain", region_name=REGION)
    sts = session.client("sts", config=CONFIG).get_caller_identity()
    require(sts["Account"] == ACCOUNT, "Wrong account")
    ct = session.client("cloudtrail", config=CONFIG)
    arn = trail_arn.split(":", 5)
    require(len(arn) == 6 and arn[2] == "cloudtrail" and arn[5].startswith("trail/"), "Expected trail ARN")
    home = session.client("cloudtrail", region_name=arn[3], config=CONFIG)
    trail = home.get_trail(Name=trail_arn)["Trail"]
    require(trail["HomeRegion"] == REGION or trail["IsMultiRegionTrail"], "Trail does not cover Ohio")
    require(home.get_trail_status(Name=trail_arn)["IsLogging"], "Trail is stopped")
    require(covers_ssm_reads(home.get_event_selectors(TrailName=trail_arn)), "Trail does not cover SSM management reads")
    eb = session.client("events", config=CONFIG)
    require(eb.describe_rule(Name=RULE)["State"] == "ENABLED_WITH_ALL_CLOUDTRAIL_MANAGEMENT_EVENTS",
            "Deployed application rule does not receive read-only management events")
    targets = eb.list_targets_by_rule(Rule=RULE)["Targets"]
    require(len(targets) == 1 and targets[0]["Arn"] == f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:alertchain-backend"
            and not {"Input", "InputPath", "InputTransformer"}.intersection(targets[0]), "Unexpected delivery target")
    ddb = session.client("dynamodb", config=CONFIG)
    before = baseline_ids(ddb)
    start = datetime.now(timezone.utc).replace(microsecond=0)
    marker = "/alertchain/verification/" + uuid4().hex
    print("Baseline keys:", len(before), "caller:", sts["Arn"], "start UTC:", start.isoformat(), flush=True)
    response = session.client("ssm", config=CONFIG).describe_parameters(
        ParameterFilters=[{"Key": "Name", "Option": "Equals", "Values": [marker]}], MaxResults=1)
    request_id = response["ResponseMetadata"]["RequestId"]
    print("SSM request ID:", request_id, flush=True)
    event = recorded_event(ct, start, sts["Arn"], request_id)
    alert_id = str(uuid5(NAMESPACE_URL, "cloudtrail:" + event["eventID"]))
    print("CloudTrail recorded event:", event["eventID"], "alert:", alert_id, flush=True)
    require(alert_id not in before, "Alert already in baseline")
    for attempt in range(36):
        item = ddb.get_item(TableName=TABLE, Key={"alertId": {"S": alert_id}}, ConsistentRead=True).get("Item")
        if item:
            break
        if attempt < 35:
            time.sleep(5)
    require(item, "CloudTrail recorded the event; alert missing after 36 strong reads")
    row = {key: TypeDeserializer().deserialize(value) for key, value in item.items()}
    raw = row["rawEvent"]
    for field in ("eventID", "requestID", "eventName", "eventSource", "awsRegion", "eventTime",
                  "recipientAccountId", "userIdentity"):
        require(raw[field] == event[field], f"Stored raw event mismatch at {field}")
    require(raw.get("requestParameters") == event.get("requestParameters"), "Request parameters mismatch")
    identity = event["userIdentity"]
    principal = identity.get("userName") or identity.get("sessionContext", {}).get("sessionIssuer", {}).get("userName") or identity["arn"]
    occurred = datetime.fromisoformat(event["eventTime"].replace("Z", "+00:00")).isoformat(timespec="microseconds").replace("+00:00", "Z")
    common = dict(eventName="DescribeParameters", status="New", severity="LOW", principal=principal,
                  source="AWS CloudTrail", region=REGION, resource=None)
    expected = dict(common, alertId=alert_id, alertCollection="ALERTS", eventTime=occurred,
                    eventTimeAlertId=occurred + "#" + alert_id,
                    detection=dict(rule_id="AC-CA-002", tactic="Discovery", technique_id="T1526", technique="Cloud Service Discovery"))
    require(all(row[k] == v for k, v in expected.items()), "Normalized DynamoDB record mismatch")
    path = "/alerts/" + alert_id
    alert = signed_get(session, path)
    expected = dict(common, id=alert_id, occurredAt=occurred, createdAt=row["createdTime"])
    require(all(alert[k] == v for k, v in expected.items()), "Normalized alerts API response mismatch")
    require(signed_get(session, path + "/raw-event") == {"alertId": alert_id, "rawEvent": raw}, "Raw API mismatch")
    print("PASS: correlated CloudTrail record, new normalized alert, signed detail and raw API reads", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trail-arn", required=True)
    run(parser.parse_args().trail_arn)
