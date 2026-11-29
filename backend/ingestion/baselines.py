"""Build actor baselines (normal behaviour) from benign CloudTrail records.

Only feed this benign activity: a baseline built from attack data would teach the agent that
the attack is normal. Actors are named with `caller_name`, the same name an alert's
`principal` carries, so `check_actor_baseline(actor=alert.principal)` finds the baseline.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from .cloudtrail import caller_name


def _event_time(record: dict[str, Any]) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(record.get("eventTime", "")).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else None


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def build_baselines(records: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Return {actor: baseline}. Failed calls (errorCode set) are not counted as normal."""
    acc: dict[str, dict[str, Any]] = {}
    for record in records:
        if record.get("errorCode"):
            continue
        identity = record.get("userIdentity")
        if not isinstance(identity, dict):
            continue
        try:
            actor = caller_name(identity)
        except ValueError:
            continue
        entry = acc.setdefault(actor, {
            "ips": set(), "actions": set(), "action_counts": {}, "regions": set(),
            "sources": set(), "count": 0, "first": None, "last": None,
        })
        entry["count"] += 1
        if ip := record.get("sourceIPAddress"):
            entry["ips"].add(str(ip))
        if name := record.get("eventName"):
            entry["actions"].add(str(name))
            entry["action_counts"][str(name)] = entry["action_counts"].get(str(name), 0) + 1
        if region := record.get("awsRegion"):
            entry["regions"].add(str(region))
        if source := record.get("eventSource"):
            entry["sources"].add(str(source))
        if (when := _event_time(record)) is not None:
            entry["first"] = when if entry["first"] is None else min(entry["first"], when)
            entry["last"] = when if entry["last"] is None else max(entry["last"], when)

    def days_observed(e: dict[str, Any]) -> int:
        if e["first"] is None or e["last"] is None:
            return 0
        return max(1, (e["last"] - e["first"]).days + 1)

    return {
        actor: {
            "actor": actor,
            "known_ips": sorted(e["ips"]),
            "typical_actions": sorted(e["actions"]),
            "action_counts": dict(sorted(e["action_counts"].items())),
            "regions": sorted(e["regions"]),
            "event_sources": sorted(e["sources"]),
            "event_count": e["count"],
            "days_observed": days_observed(e),
            "first_seen": _iso(e["first"]) if e["first"] else None,
            "last_seen": _iso(e["last"]) if e["last"] else None,
        }
        for actor, e in acc.items()
    }
