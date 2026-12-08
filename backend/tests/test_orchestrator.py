from agent import StepLimiter
from domain.investigation import Confidence, InvestigationStatus, Severity
from support import (
    INVESTIGATION_ID,
    FakeBedrockRuntime,
    conclusion_json,
    final_response,
    make_harness,
    tool_use_response,
)

EV1, EV2, EV3 = (f"{INVESTIGATION_ID}-ev-{n}" for n in (1, 2, 3))


def test_tool_calls_then_final_answer_completes_with_cited_evidence():
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}, "tu-1",
                          text="<thinking>Start with the alert and nearby events.</thinking>"),
        tool_use_response("check_actor_baseline",
                          {"actor": "alice.dev", "source_ip": "203.0.113.50",
                           "event_name": "CreateAccessKey"}, "tu-2"),
        tool_use_response("create_incident",
                          {"title": "Possible credential compromise: alice.dev",
                           "severity": "HIGH",
                           "summary": "New-IP login without MFA, then CreateAccessKey.",
                           "evidence_ids": [EV1, EV2]}, "tu-3"),
        final_response("<thinking>Evidence is consistent.</thinking>"
                       + conclusion_json([EV1, EV2, EV3])),
    ])
    h = make_harness(runtime)

    inv = h.run()

    assert inv.status is InvestigationStatus.COMPLETED
    assert inv.conclusion.severity is Severity.HIGH
    assert inv.conclusion.confidence is Confidence.HIGH
    assert inv.conclusion.evidence_ids == (EV1, EV2, EV3)
    assert len(inv.conclusion.attack_chain.stages) == 2

    # Every step is recorded: 3 tool calls + the final answer.
    assert [s.tool_name for s in inv.steps] == [
        "get_related_events", "check_actor_baseline", "create_incident", None]
    assert [s.step_no for s in inv.steps] == [1, 2, 3, 4]
    assert inv.steps[0].thought == "Start with the alert and nearby events."
    assert inv.steps[0].tool_output["evidence_id"] == EV1

    # Every tool result is Evidence.
    evidence = {e.id: e for e in h.evidence.list_for_investigation(INVESTIGATION_ID)}
    assert [evidence[i].source for i in (EV1, EV2, EV3)] == [
        "get_related_events", "check_actor_baseline", "create_incident"]
    baseline = evidence[EV2].raw["output"]
    assert baseline["ip_is_known"] is False and baseline["action_is_typical"] is False
    events = evidence[EV1].raw["output"]["related_events"]
    assert [e["event_name"] for e in events] == ["ConsoleLogin", "CreateAccessKey"]

    assert len(h.incidents.incidents) == 1
    assert h.incidents.incidents[0]["evidence_ids"] == [EV1, EV2]

    # Persisted state matches what run() returned.
    assert h.investigations.get(INVESTIGATION_ID) == inv

    # Requests sent to Bedrock: defaults, maxTokens 600, tool config, tool results with IDs.
    first, second = runtime.requests[0], runtime.requests[1]
    assert first["modelId"] == "us.amazon.nova-micro-v1:0"
    assert first["inferenceConfig"]["maxTokens"] == 600
    # The agent is offered the registry tools plus the submit_conclusion final-answer tool.
    assert [t["toolSpec"]["name"] for t in first["toolConfig"]["tools"]] == \
        [*h.tool_names, "submit_conclusion"]
    tool_result = second["messages"][-1]["content"][0]["toolResult"]
    assert tool_result["toolUseId"] == "tu-1"
    assert tool_result["status"] == "success"
    assert tool_result["content"][0]["json"]["evidence_id"] == EV1


def test_step_limit_reached_needs_human_review():
    runtime = FakeBedrockRuntime(
        lambda i: tool_use_response("get_related_events", {"alert_id": "A-1"}, f"tu-{i}"))
    h = make_harness(runtime)

    inv = h.run()

    assert inv.status is InvestigationStatus.NEEDS_HUMAN_REVIEW
    assert "step limit of 10" in inv.status_reason
    assert len(runtime.requests) == 10
    assert len(inv.steps) == 10
    assert inv.conclusion is None
    assert h.investigations.get(INVESTIGATION_ID).status is InvestigationStatus.NEEDS_HUMAN_REVIEW


def test_timeout_needs_human_review():
    clock = {"t": 0.0}

    def advance():
        clock["t"] += 50.0  # each model call "takes" 50s

    runtime = FakeBedrockRuntime(
        lambda i: tool_use_response("get_related_events", {"alert_id": "A-1"}, f"tu-{i}"),
        on_call=advance)
    h = make_harness(runtime, lambda: StepLimiter(timeout_seconds=90, clock=lambda: clock["t"]))

    inv = h.run()

    assert inv.status is InvestigationStatus.NEEDS_HUMAN_REVIEW
    assert "timeout of 90s" in inv.status_reason
    assert len(runtime.requests) == 2


def test_unknown_tool_returns_error_to_model_and_run_continues():
    runtime = FakeBedrockRuntime([
        tool_use_response("delete_user", {"user": "alice.dev"}, "tu-1"),
        tool_use_response("get_related_events", {"alert_id": "A-1"}, "tu-2"),
        final_response(conclusion_json([EV1])),
    ])
    h = make_harness(runtime)

    inv = h.run()

    # The model saw an error result for the unknown tool.
    error_result = runtime.requests[1]["messages"][-1]["content"][0]["toolResult"]
    assert error_result["toolUseId"] == "tu-1"
    assert error_result["status"] == "error"
    assert "unknown tool 'delete_user'" in error_result["content"][0]["text"]

    # Recorded as a step, but not as Evidence.
    assert inv.steps[0].tool_name == "delete_user"
    assert "unknown tool" in inv.steps[0].tool_output["error"]
    evidence = h.evidence.list_for_investigation(INVESTIGATION_ID)
    assert [e.id for e in evidence] == [EV1]
    assert evidence[0].source == "get_related_events"

    assert inv.status is InvestigationStatus.COMPLETED


def test_thinking_is_stripped_from_final_answer():
    # The thinking text contains braces: if it were not stripped, JSON extraction would fail.
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}),
        final_response("<thinking>I will answer with the {json} object now.</thinking>\n"
                       + conclusion_json([EV1])),
    ])
    h = make_harness(runtime)

    inv = h.run()

    assert inv.status is InvestigationStatus.COMPLETED
    assert "<thinking>" not in inv.conclusion.summary
    assert inv.steps[-1].thought == "I will answer with the {json} object now."


def test_conclusion_without_citations_needs_human_review():
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}),
        final_response(conclusion_json([], attack_chain=[])),
        final_response(conclusion_json([], attack_chain=[])),  # repair retry: still uncited
    ])
    inv = make_harness(runtime).run()

    assert inv.status is InvestigationStatus.NEEDS_HUMAN_REVIEW
    assert "cites no evidence" in inv.status_reason


def test_conclusion_citing_invented_evidence_needs_human_review():
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}),
        final_response(conclusion_json([EV1, "INV-1-ev-99"])),
        final_response(conclusion_json([EV1, "INV-1-ev-99"])),  # repair retry: still invented id
    ])
    inv = make_harness(runtime).run()

    assert inv.status is InvestigationStatus.NEEDS_HUMAN_REVIEW
    assert "INV-1-ev-99" in inv.status_reason


def test_submit_conclusion_tool_completes_with_attack_chain():
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}),
        tool_use_response("submit_conclusion", {
            "summary": "Credential compromise then persistence.", "disposition": "TRUE_POSITIVE",
            "severity": "HIGH", "confidence": "HIGH",
            "attack_chain": [
                {"description": "Console login from new IP", "evidence_ids": [EV1]},
                {"description": "CreateAccessKey for persistence", "evidence_ids": [EV1]},
            ],
            "evidence_ids": [EV1],
        }),
    ])
    inv = make_harness(runtime).run()

    assert inv.status is InvestigationStatus.COMPLETED
    assert len(inv.conclusion.attack_chain.stages) == 2
    assert inv.conclusion.severity.value == "HIGH"
    assert inv.conclusion.disposition.value == "TRUE_POSITIVE"  # the agent's verdict is carried through


def test_submit_conclusion_without_disposition_is_retried_then_completes():
    # disposition is required too: a call that fills the other fields but omits the verdict
    # classification is partial, and the agent is asked to resubmit rather than escalating.
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}, "tu-1"),
        tool_use_response("submit_conclusion", {
            "summary": "Legitimate automation reading its own parameter.",
            "severity": "LOW", "confidence": "HIGH",
            "attack_chain": [{"description": "Parameter read", "evidence_ids": [EV1]}],
            "evidence_ids": [EV1]}, "tu-2"),  # no disposition
        tool_use_response("submit_conclusion", {
            "summary": "Legitimate automation reading its own parameter.", "disposition": "BENIGN",
            "severity": "LOW", "confidence": "HIGH",
            "attack_chain": [{"description": "Parameter read", "evidence_ids": [EV1]}],
            "evidence_ids": [EV1]}, "tu-3"),
    ])
    inv = make_harness(runtime).run()

    assert inv.status is InvestigationStatus.COMPLETED
    assert inv.conclusion.disposition.value == "BENIGN"
    assert runtime.requests[-1]["messages"][-1]["content"][0]["toolResult"]["status"] == "error"


def test_missing_top_level_citations_inherit_only_ids_cited_by_stages():
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}),
        tool_use_response("check_actor_baseline", {"actor": "alice.dev"}),
        tool_use_response("submit_conclusion", {
            "summary": "Reviewed actor history", "disposition": "BENIGN",
            "severity": "LOW", "confidence": "MEDIUM",
            "attack_chain": [{"description": "Actor baseline checked", "evidence_ids": [EV2]}]}),
    ])
    inv = make_harness(runtime).run()
    assert inv.status is InvestigationStatus.COMPLETED
    assert inv.conclusion.evidence_ids == (EV2,)


def test_uncited_structured_verdict_is_retried_then_escalates_naming_evidence_ids():
    # A verdict with the prose fields filled but no citations is a partial call: the agent is asked
    # to resubmit, and if it stays uncited it escalates naming evidence_ids (it used to escalate on
    # the first attempt).
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}, "tu-1"),
        tool_use_response("submit_conclusion", {
            "summary": "Secret retrieval by an unbaselined role.",
            "severity": "HIGH", "confidence": "MEDIUM",
            "attack_chain": [], "evidence_ids": []}, "tu-2"),
        tool_use_response("submit_conclusion", {
            "summary": "Secret retrieval by an unbaselined role.",
            "severity": "HIGH", "confidence": "MEDIUM",
            "attack_chain": [], "evidence_ids": []}, "tu-3"),
    ])
    inv = make_harness(runtime, limiter_factory=lambda: StepLimiter(max_steps=3)).run()

    assert inv.status is InvestigationStatus.NEEDS_HUMAN_REVIEW
    assert "evidence_ids" in inv.status_reason
    assert inv.conclusion is None


def test_unknown_evidence_citation_escalates_once_resubmits_run_out():
    # Still bounded: if the agent keeps citing an id that does not exist, the run escalates and
    # names the id (it now gets a resubmit first, so allow only two model calls here).
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}),
        tool_use_response("submit_conclusion", {
            "summary": "x", "disposition": "TRUE_POSITIVE", "severity": "HIGH", "confidence": "LOW",
            "attack_chain": [], "evidence_ids": [EV1, "INV-1-ev-99"]}),
    ])
    inv = make_harness(runtime, limiter_factory=lambda: StepLimiter(max_steps=2)).run()

    assert inv.status is InvestigationStatus.NEEDS_HUMAN_REVIEW
    assert "INV-1-ev-99" in inv.status_reason


# A complete, correctly cited verdict for the A-1 scenario: get_related_events returns EV1.
VALID_CONCLUSION = {
    "summary": "alice.dev created an access key after a no-MFA login from a new IP.",
    "disposition": "TRUE_POSITIVE", "severity": "HIGH", "confidence": "HIGH",
    "attack_chain": [{"description": "Login then access key creation", "evidence_ids": [EV1]}],
    "evidence_ids": [EV1],
}


def test_unknown_evidence_citation_is_retried_with_the_valid_ids_then_completes():
    # Live failures INV-4b97bd2046e0 / INV-57e6a5e1bc62: one get_related_events call yields ONE
    # evidence id for the alert and all its related events, but Haiku cited individual related
    # events under ids it numbered itself (ev-6, ev-24...). The run escalated on the spot without
    # saying which ids exist; now it is rejected with the valid ids and resubmits.
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}, "tu-1"),
        tool_use_response("submit_conclusion", {
            "summary": "Backdoor user created.", "disposition": "TRUE_POSITIVE",
            "severity": "HIGH", "confidence": "HIGH",
            "attack_chain": [
                {"description": "Created a user", "evidence_ids": [f"{INVESTIGATION_ID}-ev-6"]},
                {"description": "Created an access key", "evidence_ids": [EV1]},
            ]}, "tu-2"),
        tool_use_response("submit_conclusion", VALID_CONCLUSION, "tu-3"),
    ])
    inv = make_harness(runtime).run()

    assert inv.status is InvestigationStatus.COMPLETED
    assert inv.conclusion.evidence_ids == (EV1,)
    rejection = runtime.requests[2]["messages"][-1]["content"][0]["toolResult"]
    assert rejection["status"] == "error"
    text = rejection["content"][0]["text"]
    assert f"{INVESTIGATION_ID}-ev-6" in text  # names the invented id
    assert EV1 in text                           # and lists the ids that do exist


def test_missing_field_resubmit_lists_the_valid_evidence_ids():
    # INV-57e6a5e1bc62 left evidence_ids out three times: the resubmit only said "cite ids from
    # earlier tool calls" without saying which ids exist.
    partial = {k: v for k, v in VALID_CONCLUSION.items() if k not in ("attack_chain", "evidence_ids")}
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}, "tu-1"),
        tool_use_response("submit_conclusion", partial, "tu-2"),
        tool_use_response("submit_conclusion", VALID_CONCLUSION, "tu-3"),
    ])
    inv = make_harness(runtime).run()

    assert inv.status is InvestigationStatus.COMPLETED
    text = runtime.requests[2]["messages"][-1]["content"][0]["toolResult"]["content"][0]["text"]
    assert "evidence_ids" in text and EV1 in text


def test_prose_answer_nudge_lists_the_valid_evidence_ids():
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}, "tu-1"),
        final_response("It is malicious -- written as prose, no tool call and no JSON object."),
        tool_use_response("submit_conclusion", VALID_CONCLUSION, "tu-3"),
    ])
    inv = make_harness(runtime).run()

    assert inv.status is InvestigationStatus.COMPLETED
    nudge = runtime.requests[2]["messages"][-1]["content"][0]["text"]
    assert EV1 in nudge


def test_related_events_result_says_one_evidence_id_covers_every_related_event():
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}, "tu-1"),
        tool_use_response("submit_conclusion", VALID_CONCLUSION, "tu-2"),
    ])
    make_harness(runtime).run()

    content = runtime.requests[1]["messages"][-1]["content"][0]["toolResult"]["content"]
    assert content[0]["json"]["evidence_id"] == EV1  # the structured result is unchanged
    note = " ".join(block.get("text", "") for block in content)
    assert EV1 in note and "related event" in note and "cite" in note


def test_structured_conclusion_rejects_object_in_place_of_summary():
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}),
        tool_use_response("submit_conclusion", {
            "summary": {"invalid": True}, "disposition": "TRUE_POSITIVE",
            "severity": "HIGH", "confidence": "LOW",
            "evidence_ids": [EV1]}),
    ])
    assert make_harness(runtime).run().status is InvestigationStatus.NEEDS_HUMAN_REVIEW


def test_empty_submit_conclusion_is_retried_then_completes():
    # Haiku's failure mode: it calls submit_conclusion with the verdict in prose and empty args.
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}, "tu-1"),
        tool_use_response("submit_conclusion", {}, "tu-2",
                          text="My verdict, written as prose instead of in the tool fields."),
        tool_use_response("submit_conclusion", {
            "summary": "Discovery by an unbaselined role.", "disposition": "BENIGN", "severity": "LOW",
            "confidence": "MEDIUM",
            "attack_chain": [{"description": "Service discovery", "evidence_ids": [EV1]}],
            "evidence_ids": [EV1]}, "tu-3"),
    ])
    inv = make_harness(runtime).run()

    assert inv.status is InvestigationStatus.COMPLETED
    assert inv.conclusion.evidence_ids == (EV1,)
    # Both the empty call and the corrected resubmission are recorded.
    assert [s.tool_name for s in inv.steps] == [
        "get_related_events", "submit_conclusion", "submit_conclusion"]


def test_repeated_empty_submit_conclusion_escalates_with_missing_fields():
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}, "tu-1"),
        tool_use_response("submit_conclusion", {}, "tu-2"),
        tool_use_response("submit_conclusion", {"summary": "still prose"}, "tu-3"),
    ])
    inv = make_harness(runtime, limiter_factory=lambda: StepLimiter(max_steps=3)).run()

    assert inv.status is InvestigationStatus.NEEDS_HUMAN_REVIEW
    assert "missing required field(s)" in inv.status_reason
    assert inv.conclusion is None


def test_evidence_ids_stay_unique_when_the_index_lags(monkeypatch):
    # The evidenceByInvestigation GSI is eventually consistent; a stale read used to recompute a
    # colliding evidence id mid-run and crash longer investigations with a ValueError.
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}, "tu-1"),
        tool_use_response("check_actor_baseline", {"actor": "alice.dev"}, "tu-2"),
        tool_use_response("create_incident", {"title": "Investigate alice.dev", "severity": "HIGH",
                          "summary": "Credential activity.", "evidence_ids": [EV1, EV2]}, "tu-3"),
        tool_use_response("submit_conclusion", {
            "summary": "Correlated activity by alice.dev.", "disposition": "TRUE_POSITIVE",
            "severity": "HIGH", "confidence": "MEDIUM",
            "attack_chain": [{"description": "Access then persistence", "evidence_ids": [EV1, EV2]}],
            "evidence_ids": [EV1, EV2, EV3]}, "tu-4"),
    ])
    h = make_harness(runtime)
    # Simulate an index that never reflects writes made during this run.
    monkeypatch.setattr(h.evidence, "list_for_investigation", lambda _id: [])

    inv = h.run()

    assert inv.status is InvestigationStatus.COMPLETED
    assert inv.conclusion.evidence_ids == (EV1, EV2, EV3)  # three unique ids despite the stale index


def test_submit_conclusion_without_evidence_ids_is_retried_then_completes():
    # Haiku's other partial-call mode: summary/severity/confidence filled but no citations at all.
    # This used to skip the resubmit guard (only the prose fields were checked) and escalate on the
    # first try with "field 'evidence_ids' needs at least 1 item(s)".
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}, "tu-1"),
        tool_use_response("submit_conclusion", {
            "summary": "Snapshot shared externally by an unbaselined role.", "disposition": "TRUE_POSITIVE",
            "severity": "CRITICAL", "confidence": "HIGH"}, "tu-2"),  # no evidence_ids, no chain
        tool_use_response("submit_conclusion", {
            "summary": "Snapshot shared externally by an unbaselined role.", "disposition": "TRUE_POSITIVE",
            "severity": "CRITICAL", "confidence": "HIGH",
            "attack_chain": [{"description": "Exfil prep", "evidence_ids": [EV1]}],
            "evidence_ids": [EV1]}, "tu-3"),
    ])
    inv = make_harness(runtime).run()

    assert inv.status is InvestigationStatus.COMPLETED
    assert inv.conclusion.evidence_ids == (EV1,)
    # The resubmit request names evidence_ids as the missing field.
    assert runtime.requests[-1]["messages"][-1]["content"][0]["toolResult"]["status"] == "error"


def test_evidence_ids_derived_from_attack_chain_completes_without_resubmit():
    # Citations given only via the attack_chain stages are accepted: evidence_ids is filled from
    # them, so this is a complete call and must not trigger a resubmit.
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}, "tu-1"),
        tool_use_response("submit_conclusion", {
            "summary": "Snapshot shared externally.", "disposition": "TRUE_POSITIVE",
            "severity": "HIGH", "confidence": "MEDIUM",
            "attack_chain": [{"description": "Exfil prep", "evidence_ids": [EV1]}]}, "tu-2"),
    ])
    inv = make_harness(runtime).run()

    assert inv.status is InvestigationStatus.COMPLETED
    assert inv.conclusion.evidence_ids == (EV1,)
    assert [s.tool_name for s in inv.steps] == ["get_related_events", "submit_conclusion"]


def test_malformed_answer_at_step_limit_cannot_request_repair():
    runtime = FakeBedrockRuntime([final_response("invalid")])
    inv = make_harness(runtime, limiter_factory=lambda: StepLimiter(max_steps=1)).run()
    assert inv.status is InvestigationStatus.NEEDS_HUMAN_REVIEW
    assert len(runtime.requests) == 1


def test_malformed_final_answer_is_repaired_then_completes():
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}),
        final_response("It is malicious, but here is prose with no JSON."),  # fails to parse
        final_response(conclusion_json([EV1])),  # repair retry: valid, cited JSON
    ])
    inv = make_harness(runtime).run()

    assert inv.status is InvestigationStatus.COMPLETED
    assert inv.conclusion is not None and inv.conclusion.evidence_ids == (EV1,)


def test_prose_final_answer_retries_through_submit_conclusion_tool():
    # Haiku sometimes ends the run by writing the verdict as prose -- no tool call and no JSON.
    # The retry keeps the tools available so it can resubmit through submit_conclusion (routing
    # into the hardened structured path) instead of being forced to re-emit raw JSON and escalating.
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}, "tu-1"),
        final_response("It is malicious -- written as prose, no tool call and no JSON object."),
        tool_use_response("submit_conclusion", {
            "summary": "Secret retrieval by an unbaselined role.", "disposition": "TRUE_POSITIVE",
            "severity": "HIGH", "confidence": "HIGH",
            "attack_chain": [{"description": "Credential access", "evidence_ids": [EV1]}],
            "evidence_ids": [EV1]}, "tu-3"),
    ])
    inv = make_harness(runtime).run()

    assert inv.status is InvestigationStatus.COMPLETED
    assert inv.conclusion.evidence_ids == (EV1,)
    assert [s.tool_name for s in inv.steps] == [
        "get_related_events", None, "submit_conclusion"]


def test_non_json_final_answer_needs_human_review():
    runtime = FakeBedrockRuntime([
        final_response("Looks suspicious, please check."),
        final_response("Still just prose, no JSON."),  # repair retry: still not JSON
    ])
    inv = make_harness(runtime).run()

    assert inv.status is InvestigationStatus.NEEDS_HUMAN_REVIEW
    assert inv.steps[-1].tool_name is None


def test_invalid_tool_input_returns_error_without_evidence():
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alertId": "A-1"}),
        final_response("not json"),
        final_response("still not json"),  # repair retry
    ])
    h = make_harness(runtime)
    h.run()

    result = runtime.requests[1]["messages"][-1]["content"][0]["toolResult"]
    assert result["status"] == "error"
    assert "missing required field" in result["content"][0]["text"]
    assert h.evidence.list_for_investigation(INVESTIGATION_ID) == []


def test_create_incident_rejects_unknown_evidence():
    runtime = FakeBedrockRuntime([
        tool_use_response("create_incident",
                          {"title": "x", "severity": "HIGH", "summary": "x",
                           "evidence_ids": ["INV-1-ev-7"]}),
        final_response("not json"),
        final_response("still not json"),  # repair retry
    ])
    h = make_harness(runtime)
    h.run()

    result = runtime.requests[1]["messages"][-1]["content"][0]["toolResult"]
    assert result["status"] == "error"
    assert "unknown evidence IDs" in result["content"][0]["text"]
    assert h.incidents.incidents == []


def test_model_call_failure_marks_failed():
    class Boom:
        def converse(self, **_):
            raise RuntimeError("AccessDeniedException")

    from infra.bedrock import BedrockClient, BedrockSettings
    h = make_harness(FakeBedrockRuntime([]))
    h.orchestrator._llm = BedrockClient(BedrockSettings(), runtime_client=Boom())

    inv = h.run()

    assert inv.status is InvestigationStatus.FAILED
    assert "AccessDeniedException" in inv.status_reason


def test_token_usage_adds_up_every_model_call_and_is_logged(caplog):
    # Each scripted tool turn reports 400 in / 40 out and the final answer 900 in / 150 out.
    runtime = FakeBedrockRuntime([
        tool_use_response("get_related_events", {"alert_id": "A-1"}, "tu-1"),
        tool_use_response("check_actor_baseline", {"actor": "alice.dev"}, "tu-2"),
        final_response(conclusion_json([EV1, EV2])),
    ])
    h = make_harness(runtime)

    with caplog.at_level("INFO", logger="agent.orchestrator"):
        inv = h.run()

    assert inv.status is InvestigationStatus.COMPLETED
    usage = inv.token_usage
    assert (usage.model_calls, usage.input_tokens, usage.output_tokens) == (3, 1700, 230)
    assert h.investigations.get(INVESTIGATION_ID).token_usage == usage  # persisted with the run
    assert (f"investigation {INVESTIGATION_ID} finished COMPLETED: 3 model calls, "
            "1700 input tokens, 230 output tokens") in caplog.messages


def test_token_usage_keeps_calls_made_before_a_model_failure():
    def respond(i):
        if i == 0:
            return tool_use_response("get_related_events", {"alert_id": "A-1"}, "tu-1")
        raise RuntimeError("ThrottlingException")

    h = make_harness(FakeBedrockRuntime(respond))

    inv = h.run()

    assert inv.status is InvestigationStatus.FAILED
    # The failed call reported no usage; the one that succeeded is still counted.
    usage = h.investigations.get(INVESTIGATION_ID).token_usage
    assert (usage.model_calls, usage.input_tokens, usage.output_tokens) == (1, 400, 40)
