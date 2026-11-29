"""Detection catalog: which CloudTrail API calls become alerts, at what severity, and the MITRE
ATT&CK tactic/technique each rule detects.

template.yaml's SelectedCloudTrailRule must select exactly these events;
tests/test_detections.py checks that the two stay in sync.

Event names come from real Stratus Red Team detonations captured in our sandbox
(data/stratus/), not from documentation. MITRE IDs follow `stratus show <technique>`.
The tags describe what the rule looks for, not whether a given alert is an attack:
a benign admin action that hits the same rule carries the same tags.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from domain.alerts import Severity


@dataclass(frozen=True)
class Detection:
    rule_id: str
    source: str  # EventBridge source, e.g. aws.iam
    event_source: str  # CloudTrail eventSource, e.g. iam.amazonaws.com
    event_name: str
    severity: Severity
    tactic: str
    technique_id: str
    technique: str
    # requestParameters fields naming the affected resource, tried in order.
    resource_fields: tuple[str, ...] = ()
    # Reject the event if none of resource_fields is present (a malformed selected event).
    resource_required: bool = False

    def tags(self) -> dict[str, str]:
        return {k: v for k, v in asdict(self).items()
                if k in ("rule_id", "tactic", "technique_id", "technique")}


_IAM = "iam.amazonaws.com"
DETECTIONS: tuple[Detection, ...] = (
    # Defense Evasion -- aws.defense-evasion.cloudtrail-stop
    Detection(
        rule_id="AC-DE-001", source="aws.cloudtrail", event_source="cloudtrail.amazonaws.com",
        event_name="StopLogging", severity=Severity.HIGH,
        tactic="Defense Evasion", technique_id="T1562.008",
        technique="Impair Defenses: Disable or Modify Cloud Logs",
        resource_fields=("name",), resource_required=True,
    ),
    # Persistence -- aws.persistence.iam-backdoor-user / iam-create-admin-user
    Detection(
        rule_id="AC-PE-001", source="aws.iam", event_source=_IAM,
        event_name="CreateAccessKey", severity=Severity.MEDIUM,
        tactic="Persistence", technique_id="T1098.001",
        technique="Account Manipulation: Additional Cloud Credentials",
        resource_fields=("userName",),
    ),
    Detection(
        rule_id="AC-PE-002", source="aws.iam", event_source=_IAM,
        event_name="CreateUser", severity=Severity.MEDIUM,
        tactic="Persistence", technique_id="T1136.003",
        technique="Create Account: Cloud Account",
        resource_fields=("userName",),
    ),
    Detection(
        rule_id="AC-PE-003", source="aws.iam", event_source=_IAM,
        event_name="AttachUserPolicy", severity=Severity.HIGH,
        tactic="Privilege Escalation", technique_id="T1098.003",
        technique="Account Manipulation: Additional Cloud Roles",
        resource_fields=("userName",),
    ),
    # aws.persistence.iam-create-user-login-profile (SCP may deny it; the denied call is logged)
    Detection(
        rule_id="AC-PE-004", source="aws.iam", event_source=_IAM,
        event_name="CreateLoginProfile", severity=Severity.MEDIUM,
        tactic="Persistence", technique_id="T1098",
        technique="Account Manipulation",
        resource_fields=("userName",),
    ),
    # Credential Access -- ssm-retrieve-securestring-parameters / secretsmanager-retrieve-secrets
    Detection(
        rule_id="AC-CA-001", source="aws.ssm", event_source="ssm.amazonaws.com",
        event_name="GetParameters", severity=Severity.MEDIUM,
        tactic="Credential Access", technique_id="T1555.006",
        technique="Credentials from Password Stores: Cloud Secrets Management Stores",
        resource_fields=("names",),
    ),
    Detection(
        rule_id="AC-CA-002", source="aws.ssm", event_source="ssm.amazonaws.com",
        event_name="DescribeParameters", severity=Severity.LOW,
        tactic="Discovery", technique_id="T1526",
        technique="Cloud Service Discovery",
    ),
    Detection(
        rule_id="AC-CA-003", source="aws.secretsmanager", event_source="secretsmanager.amazonaws.com",
        event_name="GetSecretValue", severity=Severity.MEDIUM,
        tactic="Credential Access", technique_id="T1555.006",
        technique="Credentials from Password Stores: Cloud Secrets Management Stores",
        resource_fields=("secretId",),
    ),
    Detection(
        rule_id="AC-CA-004", source="aws.secretsmanager", event_source="secretsmanager.amazonaws.com",
        event_name="ListSecrets", severity=Severity.LOW,
        tactic="Discovery", technique_id="T1526",
        technique="Cloud Service Discovery",
    ),
    # Exfiltration -- s3-backdoor-bucket-policy / ec2-share-ebs-snapshot
    Detection(
        rule_id="AC-EX-001", source="aws.s3", event_source="s3.amazonaws.com",
        event_name="PutBucketPolicy", severity=Severity.HIGH,
        tactic="Exfiltration", technique_id="T1537",
        technique="Transfer Data to Cloud Account",
        resource_fields=("bucketName",),
    ),
    Detection(
        rule_id="AC-EX-002", source="aws.ec2", event_source="ec2.amazonaws.com",
        event_name="ModifySnapshotAttribute", severity=Severity.HIGH,
        tactic="Exfiltration", technique_id="T1537",
        technique="Transfer Data to Cloud Account",
        resource_fields=("snapshotId",),
    ),
)

_BY_KEY = {(d.source, d.event_source, d.event_name): d for d in DETECTIONS}
if len(_BY_KEY) != len(DETECTIONS):
    raise RuntimeError("duplicate detection for the same source/eventSource/eventName")
if len({d.rule_id for d in DETECTIONS}) != len(DETECTIONS):
    raise RuntimeError("duplicate detection rule_id")

SELECTED_SOURCES = frozenset(d.source for d in DETECTIONS)


def find_detection(source: str, event_source: str, event_name: str) -> Detection | None:
    return _BY_KEY.get((source, event_source, event_name))


def eventbridge_pattern() -> dict:
    """The EventBridge pattern that selects exactly the cataloged events."""
    by_source: dict[tuple[str, str], list[str]] = {}
    for d in DETECTIONS:
        by_source.setdefault((d.source, d.event_source), []).append(d.event_name)
    return {
        "detail-type": ["AWS API Call via CloudTrail"],
        "$or": [
            {"source": [source], "detail": {"eventSource": [event_source],
                                            "eventName": sorted(names)}}
            for (source, event_source), names in sorted(by_source.items())
        ],
    }
