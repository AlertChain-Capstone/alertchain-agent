"""Read CloudTrail records saved by the capture scripts.

`aws cloudtrail lookup-events` returns {"Events": [{"EventId": ..., "CloudTrailEvent": "<json>"}]}
where CloudTrailEvent is the full record as a JSON string. Files may also hold a plain list of
records, or {"Records": [...]} as CloudTrail writes to S3. Every form becomes a list of record
dicts (the same shape as EventBridge's `detail`).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def records_from_document(document: Any) -> list[dict[str, Any]]:
    if isinstance(document, list):
        items = document
    elif isinstance(document, dict) and "Events" in document:
        items = document["Events"]
    elif isinstance(document, dict) and "Records" in document:
        items = document["Records"]
    else:
        raise ValueError("expected lookup-events output, {'Records': [...]} or a list of records")
    records = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("each event must be an object")
        record = item.get("CloudTrailEvent", item)
        if isinstance(record, str):
            record = json.loads(record)
        if not isinstance(record, dict) or "eventName" not in record:
            raise ValueError("event is not a CloudTrail record")
        records.append(record)
    return records


def load_records(path: str | Path) -> list[dict[str, Any]]:
    return records_from_document(json.loads(Path(path).read_text(encoding="utf-8")))


def to_eventbridge_event(record: dict[str, Any]) -> dict[str, Any]:
    """Wrap a CloudTrail record the way EventBridge delivers it to the Lambda."""
    event_source = record["eventSource"]
    return {
        "version": "0",
        "id": record.get("eventID", ""),
        "detail-type": "AWS API Call via CloudTrail",
        "source": "aws." + event_source.split(".", 1)[0],
        "account": record.get("recipientAccountId", ""),
        "time": record.get("eventTime", ""),
        "region": record.get("awsRegion", ""),
        "resources": [],
        "detail": record,
    }
