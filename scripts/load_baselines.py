"""Build actor baselines from BENIGN captures only and write them to the baselines table.

    python scripts/load_baselines.py --dry-run
    python scripts/load_baselines.py                                   # local Floci
    python scripts/load_baselines.py --endpoint-url "" --expected-account 281466185607

Reads data/benign/*.json (written by scripts/benign_activity.py). Attack captures under
data/stratus/ are refused, so attacks never become "normal".
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from _common import BENIGN_DIR, STRATUS_DIR, add_dynamodb_arguments, check_dynamodb_target, dynamodb_resource

from infra.dynamodb import DynamoDBActorBaselineRepository
from ingestion.baselines import build_baselines
from ingestion.capture import load_records


def benign_files(paths: list[str]) -> list[Path]:
    files = [Path(p) for p in paths] if paths else sorted(
        f for f in BENIGN_DIR.glob("*.json")
        if not f.name.endswith(".meta.json") and f.name != "fixtures.json")
    stratus = STRATUS_DIR.resolve()
    for f in files:
        if f.resolve().is_relative_to(stratus) or f.name.endswith(".label.json"):
            sys.exit(f"Refusing {f}: baselines are built from benign activity only.")
    return files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", help="benign capture files (default data/benign/*.json)")
    parser.add_argument("--table", default="alertchain-baselines")
    parser.add_argument("--dry-run", action="store_true", help="print baselines, write nothing")
    add_dynamodb_arguments(parser)
    args = parser.parse_args(argv)

    files = benign_files(args.files)
    if not files:
        sys.exit(f"No benign captures in {BENIGN_DIR}. Run scripts/benign_activity.py first.")
    records = [r for f in files for r in load_records(f)]
    baselines = build_baselines(records)
    print(f"{len(records)} benign records from {len(files)} file(s) -> {len(baselines)} actor(s)")
    for actor, b in sorted(baselines.items()):
        print(f"  {actor}: {b['event_count']} events, {len(b['known_ips'])} IPs, "
              f"{len(b['typical_actions'])} actions, regions {b['regions']}")
    if args.dry_run:
        print(json.dumps(baselines, indent=2))
        return 0

    check_dynamodb_target(args)
    repo = DynamoDBActorBaselineRepository(dynamodb_resource(args).Table(args.table))
    for baseline in baselines.values():
        repo.put_baseline(baseline)
    print(f"Wrote {len(baselines)} baseline(s) to {args.table}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
