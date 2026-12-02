from datetime import UTC, datetime, timedelta

import pytest

from domain.alerts import Severity
from ingestion.correlation import (
    MIN_DISTINCT_TACTICS,
    MIN_SIGNALS,
    Signal,
    correlate,
    correlate_alerts,
)

T0 = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)


def sig(minute, tactic, *, actor="role/attacker", severity=Severity.MEDIUM,
        event="Event", technique="T1000", alert_id=None):
    return Signal(
        alert_id=alert_id or f"{actor}-{minute}-{event}",
        actor=actor, event_name=event, tactic=tactic, technique_id=technique,
        severity=severity, event_time=T0 + timedelta(minutes=minute),
    )


def test_a_single_signal_is_not_an_incident():
    assert correlate([sig(0, "Persistence")]) == []


def test_repeating_one_tactic_is_not_an_incident():
    # Three signals but only one tactic -> not a kill chain.
    assert correlate([sig(0, "Discovery"), sig(1, "Discovery"), sig(2, "Discovery")]) == []


def test_two_signals_two_tactics_is_below_the_signal_floor():
    # Spans two tactics but only two signals (MIN_SIGNALS is 3).
    assert MIN_SIGNALS == 3 and MIN_DISTINCT_TACTICS == 2
    assert correlate([sig(0, "Discovery"), sig(1, "Persistence")]) == []


def test_sequence_across_tactics_raises_one_incident():
    incidents = correlate([
        sig(0, "Discovery", event="ListSecrets"),
        sig(2, "Credential Access", event="GetSecretValue", severity=Severity.MEDIUM),
        sig(5, "Exfiltration", event="ModifySnapshotAttribute", severity=Severity.CRITICAL),
    ])
    assert len(incidents) == 1
    inc = incidents[0]
    assert inc.actor == "role/attacker"
    assert len(inc.signals) == 3
    # Tactics are reported in kill-chain order, not arrival order.
    assert inc.tactics == ["Discovery", "Credential Access", "Exfiltration"]
    assert inc.started_at == T0 and inc.ended_at == T0 + timedelta(minutes=5)
    assert "Discovery → Credential Access → Exfiltration" in inc.title
    assert inc.actor in inc.title


def test_breadth_and_late_stage_drive_critical_severity():
    inc = correlate([
        sig(0, "Discovery", severity=Severity.LOW),
        sig(1, "Credential Access", severity=Severity.HIGH),
        sig(2, "Privilege Escalation", severity=Severity.CRITICAL),
        sig(3, "Exfiltration", severity=Severity.CRITICAL),
    ])[0]
    # Four tactics, reaching late stages -> CRITICAL, and risk above the base point sum.
    assert inc.severity is Severity.CRITICAL
    assert inc.risk_score > 5 + 40 + 80 + 80


def test_low_severity_recon_burst_stays_low_even_when_correlated():
    inc = correlate([
        sig(0, "Discovery", severity=Severity.LOW, event="DescribeParameters"),
        sig(1, "Discovery", severity=Severity.LOW, event="ListSecrets", technique="T1526"),
        sig(2, "Credential Access", severity=Severity.LOW, event="GetParameters"),
    ])[0]
    # It is an incident (sequence across tactics) but not a high-severity one.
    assert inc.severity in (Severity.LOW, Severity.MEDIUM)


def test_a_time_gap_splits_sessions():
    # Two bursts 3 hours apart: each is scored on its own; the second is a single signal.
    incidents = correlate([
        sig(0, "Discovery"), sig(1, "Credential Access"), sig(2, "Persistence"),
        sig(180, "Exfiltration"),
    ], window=timedelta(hours=1))
    assert len(incidents) == 1
    assert len(incidents[0].signals) == 3


def test_distinct_actors_do_not_correlate_together():
    incidents = correlate([
        sig(0, "Discovery", actor="role/a"), sig(1, "Credential Access", actor="role/a"),
        sig(2, "Persistence", actor="role/a"),
        sig(0, "Discovery", actor="role/b"), sig(1, "Exfiltration", actor="role/b"),
    ])
    assert len(incidents) == 1  # only actor a reaches the bar (b has 2 signals)
    assert incidents[0].actor == "role/a"


def test_incidents_are_sorted_newest_first():
    early = [sig(m, t, actor="role/a") for m, t in
             [(0, "Discovery"), (1, "Credential Access"), (2, "Persistence")]]
    late = [sig(m, t, actor="role/b") for m, t in
            [(600, "Discovery"), (601, "Credential Access"), (602, "Exfiltration")]]
    incidents = correlate(early + late)
    assert [i.actor for i in incidents] == ["role/b", "role/a"]


def test_from_alert_parses_api_shape_and_skips_untaggable():
    good = {
        "alertId": "A-1", "principal": "role/x", "eventName": "GetSecretValue",
        "severity": "HIGH", "eventTime": "2026-11-01T12:00:00Z",
        "detection": {"tactic": "Credential Access", "technique_id": "T1555.006",
                      "signal": "Reads the plaintext value of a secret."},
    }
    s = Signal.from_alert(good)
    assert s.actor == "role/x" and s.tactic == "Credential Access" and s.severity is Severity.HIGH
    assert s.event_time == datetime(2026, 11, 1, 12, tzinfo=UTC)
    # No detection, no tactic, or no actor -> cannot correlate.
    assert Signal.from_alert({**good, "detection": None}) is None
    assert Signal.from_alert({**good, "detection": {"technique_id": "T1"}}) is None
    assert Signal.from_alert({**good, "principal": None}) is None


def test_correlate_alerts_end_to_end_over_dicts():
    def alert(i, name, tactic, sev):
        return {"alertId": f"A-{i}", "principal": "role/x", "eventName": name, "severity": sev,
                "eventTime": (T0 + timedelta(minutes=i)).isoformat(),
                "detection": {"tactic": tactic, "technique_id": "T1", "signal": ""}}

    incidents = correlate_alerts([
        alert(0, "DescribeParameters", "Discovery", "LOW"),
        alert(1, "GetSecretValue", "Credential Access", "MEDIUM"),
        alert(2, "AttachUserPolicy", "Privilege Escalation", "CRITICAL"),
    ])
    assert len(incidents) == 1
    d = incidents[0].as_dict()
    assert d["actor"] == "role/x" and d["tactics"][0] == "Discovery"
    assert len(d["signals"]) == 3 and d["risk_score"] > 0
    assert d["severity"] in {s.value for s in Severity}


@pytest.mark.parametrize("n", [MIN_SIGNALS - 1, MIN_SIGNALS])
def test_signal_floor_is_enforced(n):
    tactics = ["Discovery", "Credential Access", "Persistence", "Exfiltration"]
    signals = [sig(i, tactics[i % len(tactics)]) for i in range(n)]
    incidents = correlate(signals)
    assert len(incidents) == (0 if n < MIN_SIGNALS else 1)
