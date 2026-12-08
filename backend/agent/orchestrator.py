"""AgentOrchestrator: runs the Converse tool loop for one investigation.

Each loop iteration makes one model call. Tool calls are executed through the ToolRegistry;
every call is saved as a ReasoningStep and every successful tool result as Evidence. The run
ends COMPLETED on a valid, fully cited final answer, NEEDS_HUMAN_REVIEW when the StepLimiter
trips or the final answer is unusable, and FAILED when the model call itself fails.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any, Protocol

from domain.investigation import (
    DomainError,
    Evidence,
    EvidenceRepository,
    Investigation,
    InvestigationRepository,
    InvestigationStatus,
    ReasoningStep,
)
from infra.bedrock import LLMGatewayError, ModelTurn, ToolDefinition, ToolUse

from .conclusion_parser import ConclusionParseError, parse_conclusion
from .conclusion_tool import CONCLUSION_TOOL, SUBMIT_CONCLUSION, conclusion_from_tool_input
from .prompts import REPAIR_PROMPT, SYSTEM_PROMPT, initial_user_message
from .registry import ToolRegistry, UnknownToolError, validate_input
from .step_limiter import StepLimiter
from .tools import ToolContext, ToolInputError

_UNUSABLE_STOP_REASONS = {"guardrail_intervened", "content_filtered"}

logger = logging.getLogger(__name__)
# Lambda's text log format leaves the root logger at WARNING; the per-run token line below is
# INFO and must still reach CloudWatch, where Logs Insights can add it up.
logger.setLevel(logging.INFO)


def _valid_ids(evidence_ids: list[str]) -> str:
    """The evidence ids the agent may cite, for rejection messages."""
    return ", ".join(evidence_ids) if evidence_ids else "none yet (gather evidence with a tool first)"


class LLMGateway(Protocol):
    def converse(
        self, system: str, messages: list[dict[str, Any]], tools: Iterable[ToolDefinition] = ()
    ) -> ModelTurn: ...


class InvestigationNotFoundError(LookupError):
    pass


class AgentOrchestrator:
    def __init__(
        self,
        llm: LLMGateway,
        registry: ToolRegistry,
        investigations: InvestigationRepository,
        evidence: EvidenceRepository,
        limiter_factory: Callable[[], StepLimiter] = StepLimiter,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._llm = llm
        self._registry = registry
        self._investigations = investigations
        self._evidence = evidence
        self._limiter_factory = limiter_factory
        self._now = now

    def run(self, investigation_id: str) -> Investigation:
        inv = self._investigations.get(investigation_id)
        if inv is None:
            raise InvestigationNotFoundError(investigation_id)
        if inv.status is not InvestigationStatus.RUNNING:
            raise DomainError(f"investigation {inv.id} is {inv.status}, not RUNNING")

        limiter = self._limiter_factory()
        limiter.start()
        messages: list[dict[str, Any]] = [
            {"role": "user", "content": [{"text": initial_user_message(inv.alert_id)}]}
        ]

        tools = [*self._registry.tools, CONCLUSION_TOOL]
        # Track evidence ids in memory for the run. The evidenceByInvestigation GSI is eventually
        # consistent, so counting it per tool call can recompute a colliding id mid-run -- which
        # raised "evidence ... already exists" and crashed longer investigations.
        evidence_ids: list[str] = [e.id for e in self._evidence.list_for_investigation(inv.id)]
        last_reject: str | None = None
        free_text_retried = False
        while True:
            if reason := limiter.limit_reason():
                inv.escalate(last_reject or reason)
                break
            try:
                turn = self._llm.converse(SYSTEM_PROMPT, messages, tools)
            except LLMGatewayError as exc:
                inv.fail(str(exc))
                break
            limiter.record_step()
            inv.record_model_call(turn.input_tokens, turn.output_tokens)

            # The final verdict arrives as a submit_conclusion tool call (validated structured
            # output), not free text -- so it can never be malformed JSON.
            conclusion_use = next(
                (tu for tu in turn.tool_uses if tu.name == SUBMIT_CONCLUSION), None)
            if conclusion_use is not None:
                done, last_reject = self._finish_structured(
                    inv, turn, conclusion_use, messages, evidence_ids,
                    retry=len(turn.tool_uses) == 1)
                if done:
                    break
                self._investigations.save(inv)  # empty conclusion -> asked the model to resubmit
                continue

            if turn.tool_uses:
                messages.append(turn.assistant_message)
                results = [self._run_tool(inv, tool_use, turn, evidence_ids)
                           for tool_use in turn.tool_uses]
                messages.append({"role": "user", "content": results})
                self._investigations.save(inv)  # persist progress after every step
                continue

            # The model ended its turn in prose instead of calling submit_conclusion. Ask it to
            # resubmit through the tool (tools stay available) -- bounded like the structured path
            # -- rather than escalating on the first slip.
            done, last_reject = self._finish(
                inv, turn, messages, limiter, evidence_ids, retry=not free_text_retried)
            if done:
                break
            free_text_retried = True
            self._investigations.save(inv)  # prose answer -> asked the model to resubmit
            continue

        self._investigations.save(inv)
        usage = inv.token_usage
        logger.info(
            "investigation %s finished %s: %d model calls, %d input tokens, %d output tokens",
            inv.id, inv.status.value, usage.model_calls, usage.input_tokens, usage.output_tokens)
        return inv

    def _run_tool(self, inv: Investigation, tool_use: ToolUse, turn: ModelTurn,
                  evidence_ids: list[str]) -> dict[str, Any]:
        context = ToolContext(
            investigation_id=inv.id,
            alert_id=inv.alert_id,
            known_evidence_ids=frozenset(evidence_ids),
        )
        try:
            result = self._registry.execute(tool_use.name, tool_use.input, context)
        except (UnknownToolError, ToolInputError) as exc:
            return self._tool_error(inv, tool_use, turn, str(exc))
        except Exception:  # a broken tool/repository must not crash the run
            return self._tool_error(inv, tool_use, turn, f"tool {tool_use.name!r} failed")

        evidence = Evidence(
            id=f"{inv.id}-ev-{len(evidence_ids) + 1}",
            investigation_id=inv.id,
            source=tool_use.name,
            summary=result.summary,
            raw={"tool_input": tool_use.input, "output": result.data},
        )
        try:
            self._evidence.add(evidence)
        except ValueError:
            # The id already exists (e.g. a retried async invocation of this same run). Don't
            # crash: report it so the model can continue without a duplicate.
            return self._tool_error(inv, tool_use, turn, f"{tool_use.name!r} result already recorded")
        evidence_ids.append(evidence.id)
        self._add_step(
            inv,
            turn,
            tool_use,
            {"evidence_id": evidence.id, "summary": result.summary, "data": result.data},
        )
        content: list[dict[str, Any]] = [{"json": {"evidence_id": evidence.id, "result": result.data}}]
        if result.note:
            content.append({"text": f"evidence_id {evidence.id}: {result.note}"})
        return {
            "toolResult": {
                "toolUseId": tool_use.tool_use_id,
                "content": content,
                "status": "success",
            }
        }

    def _tool_error(
        self, inv: Investigation, tool_use: ToolUse, turn: ModelTurn, message: str
    ) -> dict[str, Any]:
        # Errors are recorded as steps but are not Evidence: they are not facts.
        self._add_step(inv, turn, tool_use, {"error": message})
        return {
            "toolResult": {
                "toolUseId": tool_use.tool_use_id,
                "content": [{"text": f"Error: {message}"}],
                "status": "error",
            }
        }

    def _finish_structured(self, inv: Investigation, turn: ModelTurn, tool_use: ToolUse,
                           messages: list[dict[str, Any]], evidence_ids: list[str],
                           retry: bool) -> tuple[bool, str | None]:
        """Complete from a submit_conclusion call, accepting only citations it supplies.

        Some models (notably Haiku) call submit_conclusion with the verdict written in prose and
        the tool arguments left empty; Bedrock does not enforce required tool fields, so that
        empty call reaches here. When any required field is missing -- including evidence_ids left
        empty while the prose fields are filled -- ask the model to resubmit with them filled
        (bounded by the StepLimiter) instead of escalating on the first attempt.
        Returns (done, rejection_reason); done=False means a resubmit was requested."""
        self._add_step(inv, turn, tool_use, {"conclusion": tool_use.input})
        data = dict(tool_use.input)
        # Citations may be supplied directly as evidence_ids or implied by the attack_chain
        # stages; accept either, then treat the merged list as the required citation field.
        if not data.get("evidence_ids"):
            data["evidence_ids"] = [eid for stage in data.get("attack_chain") or []
                                    for eid in (stage.get("evidence_ids") or [])]
        # The fields a usable, defensible verdict must carry. Haiku sometimes submits the prose
        # fields (summary/severity/confidence) but leaves evidence_ids empty -- that is a partial
        # call too, so include it here and ask the model to resubmit (bounded by the StepLimiter)
        # rather than escalating on the first attempt.
        required = {
            "disposition": data.get("disposition"),
            "summary": data.get("summary"),
            "severity": data.get("severity"),
            "confidence": data.get("confidence"),
            "evidence_ids": data.get("evidence_ids"),
        }
        if retry and not all(required.values()):
            missing = [field for field, value in required.items() if not value]
            self._resubmit(messages, turn, tool_use, f"was missing {missing}", evidence_ids)
            return False, f"final answer rejected: missing required field(s): {missing}"

        known_ids = set(evidence_ids)
        try:
            validate_input(CONCLUSION_TOOL.input_schema, data)
            stage_schema = CONCLUSION_TOOL.input_schema["properties"]["attack_chain"]["items"]
            for stage in data.get("attack_chain", []):
                validate_input(stage_schema, stage)
            conclusion = conclusion_from_tool_input(data)
        except (KeyError, TypeError, ValueError, DomainError) as exc:
            inv.escalate(f"final answer rejected: {exc}")
            return True, None
        # One get_related_events call yields ONE evidence id for the alert and all its related
        # events, but Haiku cites individual related events under ids it numbers itself (seen
        # live as ev-6..ev-8 and ev-24..ev-27). Escalating on the spot left it no way to correct
        # that, so name the unknown ids, list the real ones and let it resubmit -- bounded by the
        # StepLimiter like the missing-field case. Citations are never rewritten for it.
        unknown = sorted(conclusion.cited_evidence_ids() - known_ids)
        if retry and unknown:
            self._resubmit(messages, turn, tool_use,
                           f"cited evidence ids that do not exist: {unknown}", evidence_ids)
            return False, f"final answer rejected: conclusion cites unknown evidence: {unknown}"
        try:
            inv.complete(conclusion, known_ids)
        except DomainError as exc:
            inv.escalate(f"final answer rejected: {exc}")
        return True, None

    @staticmethod
    def _resubmit(messages: list[dict[str, Any]], turn: ModelTurn, tool_use: ToolUse,
                  problem: str, evidence_ids: list[str]) -> None:
        """Reject a submit_conclusion call and ask for a corrected one, listing the valid ids."""
        messages.append(turn.assistant_message)
        messages.append({"role": "user", "content": [{
            "toolResult": {
                "toolUseId": tool_use.tool_use_id,
                "status": "error",
                "content": [{"text": (
                    f"Rejected: submit_conclusion {problem}. Do not write the verdict as text. "
                    "Call submit_conclusion once more with every field filled as tool arguments: "
                    "disposition, summary, severity, confidence, attack_chain, and evidence_ids. "
                    f"The only valid evidence ids are: {_valid_ids(evidence_ids)}. Cite only these, "
                    "exactly as written; each one covers everything its tool call returned.")}],
            }
        }]})

    def _finish(self, inv: Investigation, turn: ModelTurn, messages: list[dict[str, Any]],
                limiter: StepLimiter, evidence_ids: list[str],
                retry: bool) -> tuple[bool, str | None]:
        """Complete from a turn that ended without a submit_conclusion call.

        The model answered in prose. If that prose is a valid, cited JSON conclusion, complete.
        Otherwise ask it to resubmit -- with the tools still available, so a corrected call goes
        through submit_conclusion and into the hardened structured path instead of being forced
        back into raw-text JSON. One such nudge (then the StepLimiter) bounds it, the same way the
        structured path is bounded. Returns (done, rejection_reason); done=False means a resubmit
        was requested."""
        self._add_step(inv, turn, None, None)
        if turn.stop_reason in _UNUSABLE_STOP_REASONS:
            inv.escalate(f"model stopped with {turn.stop_reason}")
            return True, None
        known_ids = set(evidence_ids)
        try:
            inv.complete(parse_conclusion(turn.text), known_ids)
            return True, None
        except (ConclusionParseError, DomainError) as exc:
            first_error = str(exc)  # bind before the except block clears the name
        if not retry or limiter.limit_reason():
            inv.escalate(f"final answer rejected: {first_error}")
            return True, None
        messages.append(turn.assistant_message)
        messages.append({"role": "user", "content": [{
            "text": REPAIR_PROMPT.format(error=first_error, valid_ids=_valid_ids(evidence_ids))}]})
        return False, f"final answer rejected: {first_error}"

    def _add_step(
        self,
        inv: Investigation,
        turn: ModelTurn,
        tool_use: ToolUse | None,
        tool_output: dict[str, Any] | None,
    ) -> None:
        inv.add_step(
            ReasoningStep(
                step_no=len(inv.steps) + 1,
                thought=turn.thinking or turn.text,
                tool_name=tool_use.name if tool_use else None,
                tool_input=dict(tool_use.input) if tool_use else None,
                tool_output=tool_output,
                timestamp=self._now(),
            )
        )
