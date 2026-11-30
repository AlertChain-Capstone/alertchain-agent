"""Actor baselines in DynamoDB (table alertchain-baselines, key `actor`).

Written by scripts/load_baselines.py from benign activity only; read by check_actor_baseline.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from domain.investigation import ActorBaselineRepository


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(v) for v in value]
    return value


class DynamoDBActorBaselineRepository(ActorBaselineRepository):
    def __init__(self, table: Any) -> None:
        self._table = table

    def get_baseline(self, actor: str) -> dict[str, Any] | None:
        item = self._table.get_item(Key={"actor": actor}).get("Item")
        return _plain(item) if item else None

    def put_baseline(self, baseline: dict[str, Any]) -> None:
        if not isinstance(baseline.get("actor"), str) or not baseline["actor"]:
            raise ValueError("baseline needs a nonempty actor")
        # None is not stored, so a missing first_seen stays missing rather than NULL.
        self._table.put_item(Item={k: v for k, v in baseline.items() if v is not None})
