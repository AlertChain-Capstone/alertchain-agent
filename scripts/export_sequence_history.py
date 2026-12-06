"""Export labeled replay captures for the incident sequence comparison, without AWS."""

import argparse
import json
from collections import Counter
from pathlib import Path

from _common import DATA
from ingestion.capture import to_eventbridge_event
from ingestion.cloudtrail import CloudTrailNormalizer
from replay import attack_records, benign_records


def build_history(records):
    captures = {}
    seen = {}
    actors = {}
    stats = Counter()
    normalizer = CloudTrailNormalizer()
    for record, truth in records:
        try:
            alert = normalizer.normalize(to_eventbridge_event(record))
        except (KeyError, ValueError, TypeError):
            stats["invalid events"] += 1
            continue
        if alert is None:
            stats["unmonitored events"] += 1
            continue
        capture_id = truth["source_file"]
        label = truth["label"]
        event_id = record["eventID"]
        if event_id in seen:
            if seen[event_id] != (capture_id, label):
                raise ValueError(f"Overlapping captures include event {event_id}. Use independent recordings.")
            stats["duplicate events"] += 1
            continue
        seen[event_id] = (capture_id, label)
        row = captures.setdefault(capture_id, {"id": capture_id, "label": label, "events": []})
        pseudonyms = actors.setdefault(capture_id, {})
        actor = pseudonyms.setdefault(alert.principal, f"Actor {len(pseudonyms) + 1}")
        row["events"].append({"id": event_id, "eventName": alert.event_name,
                              "principal": actor, "eventTime": alert.event_time.isoformat()})
    for row in captures.values():
        row["events"].sort(key=lambda event: event["eventTime"])
    return list(captures.values()), stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DATA / "sequence-history.json")
    args = parser.parse_args()
    rows, skipped = build_history(attack_records() + benign_records())
    for label in ("malicious", "benign"):
        cohort = [row for row in rows if row["label"] == label]
        print(f"{label}: {len(cohort)} captures, {sum(len(row['events']) for row in cohort)} events")
    for reason, count in sorted(skipped.items()):
        print(f"{reason}: {count}")
    if not rows:
        parser.exit(1, "No labeled captures with monitored events. Check data/stratus and data/benign.\n")
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
