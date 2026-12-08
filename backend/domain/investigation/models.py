"""Investigation domain model.

Rule: every claim in a Conclusion (and in each AttackChain stage) must cite at least one
Evidence id. Evidence is only ever created from a tool result, never from model text.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any


class InvestigationStatus(StrEnum):
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    NEEDS_HUMAN_REVIEW = "NEEDS_HUMAN_REVIEW"
    FAILED = "FAILED"


class Confidence(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class Severity(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class Disposition(StrEnum):
    """The analyst-style verdict for an alert: what the activity actually was.

    This is the headline classification, separate from severity (how bad) and confidence
    (how sure). NEEDS_HUMAN_REVIEW remains an investigation *status* for when the agent could
    not produce a usable verdict at all; INCONCLUSIVE is the agent's own "I looked and cannot
    decide" verdict on a completed run.
    """

    TRUE_POSITIVE = "TRUE_POSITIVE"  # real malicious / unauthorized activity
    FALSE_POSITIVE = "FALSE_POSITIVE"  # the detection misfired; not the activity it flagged
    BENIGN = "BENIGN"  # the activity happened but is legitimate / expected
    INCONCLUSIVE = "INCONCLUSIVE"  # evidence insufficient to decide


class DomainError(ValueError):
    """Raised when an operation would break a domain rule."""


@dataclass(frozen=True)
class Evidence:
    id: str
    investigation_id: str
    source: str  # tool that produced it, e.g. "get_related_events"
    summary: str
    raw: dict[str, Any]


@dataclass(frozen=True)
class ReasoningStep:
    step_no: int
    thought: str
    tool_name: str | None
    tool_input: dict[str, Any] | None
    tool_output: dict[str, Any] | None
    timestamp: datetime


@dataclass(frozen=True)
class AttackChainStage:
    description: str
    evidence_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.evidence_ids:
            raise DomainError(f"attack chain stage {self.description!r} cites no evidence")


@dataclass(frozen=True)
class AttackChain:
    stages: tuple[AttackChainStage, ...] = ()

    @property
    def evidence_ids(self) -> set[str]:
        return {eid for stage in self.stages for eid in stage.evidence_ids}


@dataclass(frozen=True)
class Conclusion:
    summary: str
    severity: Severity
    confidence: Confidence
    attack_chain: AttackChain
    evidence_ids: tuple[str, ...]
    # Defaulted so older records and the free-text fallback stay valid; the submit_conclusion
    # tool requires the agent to set it on every live verdict.
    disposition: Disposition = Disposition.INCONCLUSIVE

    def __post_init__(self) -> None:
        if not self.evidence_ids:
            raise DomainError("conclusion cites no evidence")

    def cited_evidence_ids(self) -> set[str]:
        return set(self.evidence_ids) | self.attack_chain.evidence_ids


@dataclass(frozen=True)
class TokenUsage:
    """Model calls and tokens one investigation used, as reported by the model provider.

    Tokens only, no prices: prices change and differ per model and endpoint, so cost is worked
    out from these counts when it is needed."""

    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def plus(self, input_tokens: int, output_tokens: int) -> TokenUsage:
        return TokenUsage(self.model_calls + 1, self.input_tokens + input_tokens,
                          self.output_tokens + output_tokens)


@dataclass
class Investigation:
    id: str
    alert_id: str
    status: InvestigationStatus = InvestigationStatus.RUNNING
    steps: list[ReasoningStep] = field(default_factory=list)
    conclusion: Conclusion | None = None
    status_reason: str | None = None
    token_usage: TokenUsage = field(default_factory=TokenUsage)

    def record_model_call(self, input_tokens: int, output_tokens: int) -> None:
        self.token_usage = self.token_usage.plus(input_tokens, output_tokens)

    def add_step(self, step: ReasoningStep) -> None:
        self._require_running()
        expected = len(self.steps) + 1
        if step.step_no != expected:
            raise DomainError(f"expected step_no {expected}, got {step.step_no}")
        self.steps.append(step)

    def complete(self, conclusion: Conclusion, known_evidence_ids: set[str]) -> None:
        self._require_running()
        unknown = conclusion.cited_evidence_ids() - known_evidence_ids
        if unknown:
            raise DomainError(f"conclusion cites unknown evidence: {sorted(unknown)}")
        self.conclusion = conclusion
        self.status = InvestigationStatus.COMPLETED
        self.status_reason = None

    def escalate(self, reason: str) -> None:
        self._require_running()
        self.status = InvestigationStatus.NEEDS_HUMAN_REVIEW
        self.status_reason = reason

    def fail(self, reason: str) -> None:
        self._require_running()
        self.status = InvestigationStatus.FAILED
        self.status_reason = reason

    def _require_running(self) -> None:
        if self.status is not InvestigationStatus.RUNNING:
            raise DomainError(f"investigation {self.id} is {self.status}, not RUNNING")
