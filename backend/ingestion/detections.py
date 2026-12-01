"""Detection catalog: which CloudTrail API calls become alerts, at what severity, and the MITRE
ATT&CK tactic/technique each rule detects.

Two layers:
  * The rule layer picks the event and gives it a base severity + MITRE tags.
  * The condition layer (new) inspects the request itself and raises the severity when the
    request shows a stronger signal -- e.g. AttachUserPolicy is HIGH, but attaching
    AdministratorAccess is CRITICAL; ModifySnapshotAttribute shared with an external account
    is CRITICAL. Each alert also carries a short factual `signal` describing what the request
    does, so the agent's report can say *why* a severity was chosen.

template.yaml's SelectedCloudTrailRule must select exactly these events;
tests/test_detections.py checks that the two stay in sync.

Event names and request shapes come from real Stratus Red Team detonations captured in our
sandbox (data/stratus/), not from documentation. MITRE IDs follow `stratus show <technique>`.
Conditions only ever RAISE severity, never lower it, and both the tags and the signal describe
what the request contains -- never whether a given alert is a real attack. That ground truth is
kept outside the alert, in data/labels/.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass

from domain.alerts import Severity

# How many SecureString parameters fetched in one call counts as bulk credential access.
BULK_PARAMETER_THRESHOLD = 5
# Managed-policy names that grant account-wide or IAM-wide control.
_HIGH_PRIVILEGE_POLICIES = ("administratoraccess", "poweruseraccess", "iamfullaccess")

_SEVERITY_ORDER = {Severity.LOW: 0, Severity.MEDIUM: 1, Severity.HIGH: 2, Severity.CRITICAL: 3}


def _max_severity(a: Severity, b: Severity) -> Severity:
    return a if _SEVERITY_ORDER[a] >= _SEVERITY_ORDER[b] else b


# --- condition predicates: (requestParameters, userIdentity) -> bool ----------------------
# Each inspects the real request shape captured from Stratus detonations.

def _attaches_high_privilege_policy(params: dict, identity: dict) -> bool:
    arn = params.get("policyArn")
    if not isinstance(arn, str):
        return False
    name = arn.rsplit("/", 1)[-1].casefold()
    return any(p in name for p in _HIGH_PRIVILEGE_POLICIES)


def _creates_key_for_another_user(params: dict, identity: dict) -> bool:
    target = params.get("userName")
    if not isinstance(target, str) or not target.strip():
        return False  # key for the caller's own IAM user (UserName omitted) is the base case
    return not (identity.get("type") == "IAMUser" and identity.get("userName") == target)


def _requests_secure_decryption(params: dict, identity: dict) -> bool:
    return params.get("withDecryption") is True


def _bulk_parameter_fetch(params: dict, identity: dict) -> bool:
    names = params.get("names")
    return isinstance(names, list) and len(names) >= BULK_PARAMETER_THRESHOLD


def _snapshot_add_items(params: dict) -> list:
    perm = params.get("createVolumePermission")
    if not isinstance(perm, dict):
        return []
    add = perm.get("add")
    if isinstance(add, dict):  # CloudTrail nests the list under "items"
        add = add.get("items")
    return add if isinstance(add, list) else []


def _snapshot_shared_publicly(params: dict, identity: dict) -> bool:
    return any(isinstance(i, dict) and i.get("group") == "all" for i in _snapshot_add_items(params))


def _snapshot_shared_externally(params: dict, identity: dict) -> bool:
    return any(isinstance(i, dict) and isinstance(i.get("userId"), str) and i["userId"].strip()
               for i in _snapshot_add_items(params))


def _bucket_statements(params: dict) -> list:
    policy = params.get("bucketPolicy")
    if policy is None:
        policy = params.get("policy")
    if isinstance(policy, str):
        try:
            policy = json.loads(policy)
        except ValueError:
            return []
    if not isinstance(policy, dict):
        return []
    statements = policy.get("Statement", [])
    if isinstance(statements, dict):
        return [statements]
    return statements if isinstance(statements, list) else []


def _principal_is_wildcard(principal) -> bool:
    if principal == "*":
        return True
    if isinstance(principal, dict):
        aws = principal.get("AWS")
        values = aws if isinstance(aws, list) else [aws]
        return any(v == "*" for v in values)
    return False


def _bucket_policy_grants_public(params: dict, identity: dict) -> bool:
    return any(isinstance(s, dict) and s.get("Effect") == "Allow"
               and _principal_is_wildcard(s.get("Principal"))
               for s in _bucket_statements(params))


_PREDICATES: dict[str, Callable[[dict, dict], bool]] = {
    "attaches_high_privilege_policy": _attaches_high_privilege_policy,
    "creates_key_for_another_user": _creates_key_for_another_user,
    "requests_secure_decryption": _requests_secure_decryption,
    "bulk_parameter_fetch": _bulk_parameter_fetch,
    "snapshot_shared_publicly": _snapshot_shared_publicly,
    "snapshot_shared_externally": _snapshot_shared_externally,
    "bucket_policy_grants_public": _bucket_policy_grants_public,
}


@dataclass(frozen=True)
class Condition:
    """Raises a detection's severity when the request itself shows a stronger signal."""
    predicate: str  # key into _PREDICATES
    severity: Severity
    signal: str  # factual description of what the request does (never a verdict)


@dataclass(frozen=True)
class Assessment:
    severity: Severity
    signal: str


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
    # Factual description used when no condition matches.
    base_signal: str = ""
    # Content-aware escalations, evaluated in order; the first match wins.
    conditions: tuple[Condition, ...] = ()

    def tags(self) -> dict[str, str]:
        return {k: v for k, v in asdict(self).items()
                if k in ("rule_id", "tactic", "technique_id", "technique")}

    def assess(self, parameters: dict, identity: dict) -> Assessment:
        """Base severity, raised by the first matching condition. Also returns the signal."""
        for condition in self.conditions:
            predicate = _PREDICATES.get(condition.predicate)
            if predicate is not None and predicate(parameters, identity):
                return Assessment(_max_severity(self.severity, condition.severity), condition.signal)
        return Assessment(self.severity,
                          self.base_signal or f"{self.event_name} matched rule {self.rule_id}.")


_IAM = "iam.amazonaws.com"
DETECTIONS: tuple[Detection, ...] = (
    # Defense Evasion -- aws.defense-evasion.cloudtrail-stop
    Detection(
        rule_id="AC-DE-001", source="aws.cloudtrail", event_source="cloudtrail.amazonaws.com",
        event_name="StopLogging", severity=Severity.HIGH,
        tactic="Defense Evasion", technique_id="T1562.008",
        technique="Impair Defenses: Disable or Modify Cloud Logs",
        resource_fields=("name",), resource_required=True,
        base_signal="Stops CloudTrail logging for a trail, reducing audit visibility.",
    ),
    # Persistence -- aws.persistence.iam-backdoor-user / iam-create-admin-user
    Detection(
        rule_id="AC-PE-001", source="aws.iam", event_source=_IAM,
        event_name="CreateAccessKey", severity=Severity.MEDIUM,
        tactic="Persistence", technique_id="T1098.001",
        technique="Account Manipulation: Additional Cloud Credentials",
        resource_fields=("userName",),
        base_signal="Creates a new programmatic access key.",
        conditions=(
            Condition("creates_key_for_another_user", Severity.HIGH,
                      "Creates access keys for a different IAM user than the caller."),
        ),
    ),
    Detection(
        rule_id="AC-PE-002", source="aws.iam", event_source=_IAM,
        event_name="CreateUser", severity=Severity.MEDIUM,
        tactic="Persistence", technique_id="T1136.003",
        technique="Create Account: Cloud Account",
        resource_fields=("userName",),
        base_signal="Creates a new IAM user.",
    ),
    Detection(
        rule_id="AC-PE-003", source="aws.iam", event_source=_IAM,
        event_name="AttachUserPolicy", severity=Severity.HIGH,
        tactic="Privilege Escalation", technique_id="T1098.003",
        technique="Account Manipulation: Additional Cloud Roles",
        resource_fields=("userName",),
        base_signal="Attaches a managed policy to an IAM user.",
        conditions=(
            Condition("attaches_high_privilege_policy", Severity.CRITICAL,
                      "Attaches an account-wide privileged policy "
                      "(AdministratorAccess / PowerUserAccess / IAMFullAccess) to the user."),
        ),
    ),
    # aws.persistence.iam-create-user-login-profile (SCP may deny it; the denied call is logged)
    Detection(
        rule_id="AC-PE-004", source="aws.iam", event_source=_IAM,
        event_name="CreateLoginProfile", severity=Severity.MEDIUM,
        tactic="Persistence", technique_id="T1098",
        technique="Account Manipulation",
        resource_fields=("userName",),
        base_signal="Creates a console password (login profile) for an IAM user.",
    ),
    # Credential Access -- ssm-retrieve-securestring-parameters / secretsmanager-retrieve-secrets
    Detection(
        rule_id="AC-CA-001", source="aws.ssm", event_source="ssm.amazonaws.com",
        event_name="GetParameters", severity=Severity.MEDIUM,
        tactic="Credential Access", technique_id="T1555.006",
        technique="Credentials from Password Stores: Cloud Secrets Management Stores",
        resource_fields=("names",),
        base_signal="Reads SSM parameters.",
        conditions=(
            Condition("bulk_parameter_fetch", Severity.HIGH,
                      f"Reads {BULK_PARAMETER_THRESHOLD}+ SSM parameters in one call."),
            Condition("requests_secure_decryption", Severity.HIGH,
                      "Reads SSM parameters with decryption of SecureString values requested."),
        ),
    ),
    Detection(
        rule_id="AC-CA-002", source="aws.ssm", event_source="ssm.amazonaws.com",
        event_name="DescribeParameters", severity=Severity.LOW,
        tactic="Discovery", technique_id="T1526",
        technique="Cloud Service Discovery",
        base_signal="Lists SSM parameter names (enumeration).",
    ),
    Detection(
        rule_id="AC-CA-003", source="aws.secretsmanager", event_source="secretsmanager.amazonaws.com",
        event_name="GetSecretValue", severity=Severity.MEDIUM,
        tactic="Credential Access", technique_id="T1555.006",
        technique="Credentials from Password Stores: Cloud Secrets Management Stores",
        resource_fields=("secretId",),
        base_signal="Reads the plaintext value of a secret.",
    ),
    Detection(
        rule_id="AC-CA-004", source="aws.secretsmanager", event_source="secretsmanager.amazonaws.com",
        event_name="ListSecrets", severity=Severity.LOW,
        tactic="Discovery", technique_id="T1526",
        technique="Cloud Service Discovery",
        base_signal="Lists secrets (enumeration).",
    ),
    # Exfiltration -- s3-backdoor-bucket-policy / ec2-share-ebs-snapshot
    Detection(
        rule_id="AC-EX-001", source="aws.s3", event_source="s3.amazonaws.com",
        event_name="PutBucketPolicy", severity=Severity.HIGH,
        tactic="Exfiltration", technique_id="T1537",
        technique="Transfer Data to Cloud Account",
        resource_fields=("bucketName",),
        base_signal="Replaces an S3 bucket policy.",
        conditions=(
            Condition("bucket_policy_grants_public", Severity.CRITICAL,
                      "Sets a bucket policy that allows access to a wildcard (*) principal."),
        ),
    ),
    Detection(
        rule_id="AC-EX-002", source="aws.ec2", event_source="ec2.amazonaws.com",
        event_name="ModifySnapshotAttribute", severity=Severity.HIGH,
        tactic="Exfiltration", technique_id="T1537",
        technique="Transfer Data to Cloud Account",
        resource_fields=("snapshotId",),
        base_signal="Changes the create-volume permissions on an EBS snapshot.",
        conditions=(
            Condition("snapshot_shared_publicly", Severity.CRITICAL,
                      "Shares the EBS snapshot publicly (group=all)."),
            Condition("snapshot_shared_externally", Severity.CRITICAL,
                      "Shares the EBS snapshot with another AWS account."),
        ),
    ),
)

_BY_KEY = {(d.source, d.event_source, d.event_name): d for d in DETECTIONS}
if len(_BY_KEY) != len(DETECTIONS):
    raise RuntimeError("duplicate detection for the same source/eventSource/eventName")
if len({d.rule_id for d in DETECTIONS}) != len(DETECTIONS):
    raise RuntimeError("duplicate detection rule_id")
for _d in DETECTIONS:
    for _c in _d.conditions:
        if _c.predicate not in _PREDICATES:
            raise RuntimeError(f"{_d.rule_id} references unknown predicate {_c.predicate!r}")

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
