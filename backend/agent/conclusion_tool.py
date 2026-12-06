"""The final verdict as a validated tool call instead of free-text JSON.

The agent calls `submit_conclusion` to finish. Bedrock validates the input against this schema
(types, enums, required fields), so the conclusion can never be malformed JSON -- which is what
made Haiku's free-text final answers fail to parse and left the UI's attack chain empty.
"""

from __future__ import annotations

from typing import Any

from domain.investigation import (
    AttackChain,
    AttackChainStage,
    Conclusion,
    Confidence,
    Disposition,
    Severity,
)

SUBMIT_CONCLUSION = "submit_conclusion"


class ConclusionTool:
    """A ToolDefinition (name/description/input_schema) the orchestrator offers and intercepts;
    it is never executed through the registry."""

    name = SUBMIT_CONCLUSION
    description = (
        "Submit your final verdict as this tool's arguments (disposition, summary, severity, "
        "confidence, attack_chain, evidence_ids) -- never as plain text. Call this exactly once, "
        "when you have gathered enough evidence. Classify the alert with disposition: "
        "TRUE_POSITIVE (real malicious or unauthorized activity), FALSE_POSITIVE (the detection "
        "misfired; not the activity it flagged), BENIGN (the activity happened but is legitimate "
        "or expected), or INCONCLUSIVE (the evidence is insufficient to decide). Fill every field "
        "in this call, and always include evidence_ids (at least one); a call that omits "
        "disposition or evidence_ids is partial and is rejected even if the other fields are "
        "filled. Cite only evidence_ids returned by earlier tool calls."
    )
    input_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "disposition": {"type": "string", "enum": [d.value for d in Disposition],
                            "description": "The verdict: is this a true positive, false positive, "
                                           "benign activity, or inconclusive"},
            "summary": {"type": "string", "description": "What happened and why it matters"},
            "severity": {"type": "string", "enum": [s.value for s in Severity]},
            "confidence": {"type": "string", "enum": [c.value for c in Confidence]},
            "attack_chain": {
                "type": "array",
                "description": "Ordered stages of the attack, each citing its evidence",
                "items": {
                    "type": "object",
                    "properties": {
                        "description": {"type": "string"},
                        "evidence_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                    },
                    "required": ["description", "evidence_ids"],
                    "additionalProperties": False,
                },
            },
            "evidence_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                             "description": "Every evidence_id you relied on (at least one)"},
        },
        "required": ["disposition", "summary", "severity", "confidence", "evidence_ids"],
        "additionalProperties": False,
    }


CONCLUSION_TOOL = ConclusionTool()


def conclusion_from_tool_input(data: dict[str, Any]) -> Conclusion:
    """Build a domain Conclusion from the (schema-validated) submit_conclusion input."""
    stages = tuple(
        AttackChainStage(
            description=str(stage["description"]),
            evidence_ids=tuple(dict.fromkeys(stage.get("evidence_ids") or [])),
        )
        for stage in (data.get("attack_chain") or [])
    )
    return Conclusion(
        summary=str(data["summary"]).strip(),
        severity=Severity(str(data["severity"]).upper()),
        confidence=Confidence(str(data["confidence"]).upper()),
        attack_chain=AttackChain(stages),
        evidence_ids=tuple(dict.fromkeys(data.get("evidence_ids") or [])),
        disposition=Disposition(str(data.get("disposition") or "INCONCLUSIVE").upper()),
    )
