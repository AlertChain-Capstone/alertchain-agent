"""Correlation engine: turn a stream of single-event *signals* into *incidents*.

A single CloudTrail call is rarely an incident on its own. A lone `CreateAccessKey`, or one
`ModifySnapshotAttribute`, is routine administration far more often than it is an attack. Real
SOC/XDR platforms (CrowdStrike Falcon's indicators-of-attack, Wiz's toxic combinations, Splunk's
risk-based alerting) therefore treat each detection as a low-weight *signal* and only raise an
*incident* when several signals from the same actor line up into an attack sequence across the
MITRE ATT&CK kill chain.

This module does exactly that:

    signals (per-event detections, from ingestion)  ->  correlate()  ->  incidents

An incident fires only when, for one actor inside a time window, there are at least
MIN_SIGNALS detections spanning at least MIN_DISTINCT_TACTICS MITRE tactics. Its severity comes
from accumulated risk (risk-based alerting), raised when the activity progresses through the kill
chain and reaches a late stage (privilege escalation / exfiltration / impact).

Pure and dependency-free so it can run in the ingestion Lambda (over the actor's recent alerts,
which the alertsByPrincipalAndTime GSI already serves), in replay/evaluate, and in tests.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from domain.alerts import Severity

# --- tunable policy -----------------------------------------------------------------------
# An incident needs a *sequence*, not one event: at least this many signals...
MIN_SIGNALS = 3
# ...spanning at least this many distinct MITRE tactics (one actor repeating one action is not
# a kill chain).
MIN_DISTINCT_TACTICS = 2
# Signals from one actor more than this far apart belong to separate incidents (sessionization).
DEFAULT_WINDOW = timedelta(hours=1)

# Risk points per signal severity (risk-based alerting). Summed over an incident's signals.
_SEVERITY_POINTS = {Severity.LOW: 5, Severity.MEDIUM: 15, Severity.HIGH: 40, Severity.CRITICAL: 80}

# MITRE ATT&CK kill-chain order. Lower = earlier. Progressing through more stages, and reaching a
# late stage, is what turns a cluster of noise into a campaign.
_STAGE_ORDER = {
    "Discovery": 0,
    "Credential Access": 1,
    "Defense Evasion": 2,
    "Persistence": 3,
    "Privilege Escalation": 4,
    "Lateral Movement": 5,
    "Collection": 6,
    "Exfiltration": 7,
    "Impact": 8,
}
# Tactics that mean the actor is acting on objective, not just looking around.
_LATE_STAGES = {"Privilege Escalation", "Exfiltration", "Impact"}


def _stage_rank(tactic: str) -> int:
    # Unknown tactics sort last but still count as their own stage.
    return _STAGE_ORDER.get(tactic, len(_STAGE_ORDER))


@dataclass(frozen=True)
class Signal:
    """One detection (a single suspicious API call). The unit the engine correlates."""
    alert_id: str
    actor: str
    event_name: str
    tactic: str
    technique_id: str
    severity: Severity
    event_time: datetime
    resource: str | None = None
    signal: str = ""

    @classmethod
    def from_alert(cls, alert: dict[str, Any]) -> Signal | None:
        """Build from an alert dict (the ingestion / API / replay shape). Returns None when the
        alert has no MITRE-tagged detection or no actor -- those cannot be correlated."""
        detection = alert.get("detection")
        actor = alert.get("principal")
        if not isinstance(detection, dict) or not detection.get("tactic") or not actor:
            return None
        raw_time = alert.get("eventTime") or alert.get("event_time")
        event_time = raw_time if isinstance(raw_time, datetime) else _parse_time(raw_time)
        if event_time is None:
            return None
        return cls(
            alert_id=str(alert.get("alertId") or alert.get("id") or ""),
            actor=str(actor),
            event_name=str(alert.get("eventName") or alert.get("event_name") or ""),
            tactic=str(detection["tactic"]),
            technique_id=str(detection.get("technique_id", "")),
            severity=_as_severity(alert.get("severity")),
            event_time=event_time,
            resource=alert.get("resource"),
            signal=str(detection.get("signal", "")),
        )


@dataclass
class Incident:
    """A correlated attack sequence by one actor: several signals across several tactics."""
    actor: str
    signals: list[Signal]
    risk_score: int
    severity: Severity
    started_at: datetime
    ended_at: datetime
    tactics: list[str] = field(default_factory=list)  # kill-chain order, de-duplicated

    @property
    def title(self) -> str:
        chain = " → ".join(self.tactics)
        return f"{chain} by {self.actor}"

    @property
    def summary(self) -> str:
        span = self.ended_at - self.started_at
        minutes = max(1, round(span.total_seconds() / 60))
        return (f"{len(self.signals)} correlated signals across {len(self.tactics)} MITRE "
                f"tactic(s) by {self.actor} within {minutes} min: "
                f"{' → '.join(self.tactics)}. Risk score {self.risk_score}.")

    def as_dict(self) -> dict[str, Any]:
        return {
            "actor": self.actor,
            "severity": self.severity.value,
            "risk_score": self.risk_score,
            "title": self.title,
            "summary": self.summary,
            "started_at": self.started_at.isoformat(),
            "ended_at": self.ended_at.isoformat(),
            "tactics": list(self.tactics),
            "signals": [
                {"alert_id": s.alert_id, "event_name": s.event_name, "tactic": s.tactic,
                 "technique_id": s.technique_id, "severity": s.severity.value,
                 "event_time": s.event_time.isoformat(), "resource": s.resource,
                 "signal": s.signal}
                for s in self.signals
            ],
        }


def correlate(signals: list[Signal], *, window: timedelta = DEFAULT_WINDOW) -> list[Incident]:
    """Group signals per actor, sessionize by `window`, and emit an Incident for each session
    that meets the MIN_SIGNALS / MIN_DISTINCT_TACTICS bar. Newest incidents first."""
    by_actor: dict[str, list[Signal]] = {}
    for s in signals:
        by_actor.setdefault(s.actor, []).append(s)

    incidents: list[Incident] = []
    for actor_signals in by_actor.values():
        for session in _sessionize(sorted(actor_signals, key=lambda s: s.event_time), window):
            incident = _build_incident(session)
            if incident is not None:
                incidents.append(incident)
    incidents.sort(key=lambda i: i.started_at, reverse=True)
    return incidents


def correlate_alerts(alerts: list[dict[str, Any]], *,
                     window: timedelta = DEFAULT_WINDOW) -> list[Incident]:
    """Convenience wrapper over the alert-dict shape (ingestion / API / replay)."""
    signals = [s for s in (Signal.from_alert(a) for a in alerts) if s is not None]
    return correlate(signals, window=window)


def _sessionize(ordered: list[Signal], window: timedelta) -> list[list[Signal]]:
    """Split time-ordered signals into sessions: a gap larger than `window` starts a new one."""
    sessions: list[list[Signal]] = []
    current: list[Signal] = []
    for s in ordered:
        if current and s.event_time - current[-1].event_time > window:
            sessions.append(current)
            current = []
        current.append(s)
    if current:
        sessions.append(current)
    return sessions


def _build_incident(session: list[Signal]) -> Incident | None:
    tactics_in_order = _ordered_tactics(session)
    if len(session) < MIN_SIGNALS or len(tactics_in_order) < MIN_DISTINCT_TACTICS:
        return None  # not a sequence -- stays a low-weight signal, not an incident
    risk = _risk_score(session, tactics_in_order)
    return Incident(
        actor=session[0].actor,
        signals=list(session),
        risk_score=risk,
        severity=_risk_severity(risk, tactics_in_order),
        started_at=session[0].event_time,
        ended_at=session[-1].event_time,
        tactics=tactics_in_order,
    )


def _ordered_tactics(session: list[Signal]) -> list[str]:
    """Distinct tactics present, in kill-chain stage order."""
    return sorted({s.tactic for s in session}, key=_stage_rank)


def _risk_score(session: list[Signal], tactics: list[str]) -> int:
    base = sum(_SEVERITY_POINTS.get(s.severity, 0) for s in session)
    # Breadth across the kill chain and reaching a late stage multiply the risk: a campaign that
    # progresses Discovery -> Credential Access -> Exfiltration is worse than its parts.
    progression = 1.0 + 0.25 * (len(tactics) - 1)
    if any(t in _LATE_STAGES for t in tactics):
        progression += 0.5
    return round(base * progression)


def _risk_severity(risk: int, tactics: list[str]) -> Severity:
    reaches_late = any(t in _LATE_STAGES for t in tactics)
    if risk >= 160 or (reaches_late and len(tactics) >= 3):
        return Severity.CRITICAL
    if risk >= 80:
        return Severity.HIGH
    if risk >= 40:
        return Severity.MEDIUM
    return Severity.LOW


def _as_severity(value: Any) -> Severity:
    if isinstance(value, Severity):
        return value
    try:
        return Severity(str(value).upper())
    except ValueError:
        return Severity.LOW


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
