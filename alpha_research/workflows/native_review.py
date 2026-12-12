"""Independent review of native Selection/Combo and immutable-source candidates."""
from alpha_research.agents.decisions import DecisionRequest
from alpha_research.expressions.economic_review import component_inventory, validate_review
from alpha_research.state.fingerprint import fingerprint_json

CONTRACT = "native_signal_economic_review_v1"


class NativeRevisionRequired(ValueError):
    """A well-formed independent review requests a bounded revision."""

    def __init__(self, receipt):
        super().__init__("native economic review requires revision")
        self.receipt = receipt


def construct_reviewed_native(construct, review, *, review_required, stopped=lambda: False):
    """Revalidate every proposal; only explicit REVISE permits one new proposal."""
    proposal, validated = construct({})
    if not review_required:
        return proposal, validated
    original_settings = proposal.get("settings")
    for attempt in range(2):
        if stopped():
            raise ValueError("stopped before native economic review")
        try:
            proposal["economic_review"] = review(proposal)
            return proposal, validated
        except NativeRevisionRequired as exc:
            if attempt or stopped():
                raise
            proposal, validated = construct({
                "native_review_feedback": exc.receipt,
                "rejected_proposal": proposal,
                "revision_instruction": (
                    "Address the independent review once. Preserve the original "
                    "settings, scope and source identity. Return the complete proposal."
                ),
            })
            if proposal.get("settings") != original_settings:
                raise ValueError("native revision changed the original proposal settings")
    raise AssertionError("unreachable native review state")


def review_native(recorder, identity, *, workflow, proposal, settings, evidence,
                  knowledge_pack, pack_path):
    parts = ("expression",) if workflow == "optimization_regular" else ("selection", "combo")
    request = {
        "workflow": workflow,
        "review_contract": CONTRACT,
        "parts": [{"part": part, "expression": proposal[part],
                   "components": component_inventory(proposal[part])} for part in parts],
        "proposal": {key: proposal[key] for key in (
            "hypothesis", "rationale", "failure_criterion", "changes", "experiment", "research")
            if key in proposal},
        "settings": settings,
        "evidence": evidence,
        "knowledge_pack": knowledge_pack,
    }
    result = recorder.invoke(DecisionRequest.create(
        "review_native_signal", request, identity=identity,
        knowledge_pack_ref=str(pack_path)))
    decision = result.decision
    rows = decision.get("reviews") if isinstance(decision, dict) else None
    if not isinstance(rows, list) or len(rows) != len(parts):
        raise ValueError("native economic review must cover every expression part")
    for row, expected in zip(rows, request["parts"]):
        if not isinstance(row, dict) or row.get("part") != expected["part"]:
            raise ValueError("native economic review part identity changed")
        validate_review(row, expected)
    if (decision.get("overall_verdict") not in ("PASS", "REVISE", "REJECT")
            or type(decision.get("overall_hypothesis_consistent")) is not bool
            or type(decision.get("overall_material_risk_unresolved")) is not bool
            or not isinstance(decision.get("overall_reason"), str)
            or not decision["overall_reason"].strip()
            or not isinstance(decision.get("overall_risks"), list)
            or any(not isinstance(v, str) or not v.strip() for v in decision["overall_risks"])):
        raise ValueError("native combined economic review did not pass")
    receipt = {"contract": CONTRACT, "input_sha256": fingerprint_json(request),
               "model_call_id": result.call_id,
               "model_session_id": result.identity.session_id, "decision": decision}
    verdicts = [decision["overall_verdict"], *(row["verdict"] for row in rows)]
    if "REJECT" in verdicts:
        raise ValueError("native economic review rejected the proposal")
    if decision["overall_verdict"] == "PASS" and (
            decision["overall_hypothesis_consistent"] is not True
            or decision["overall_material_risk_unresolved"] is not False
            or any(row["verdict"] != "PASS" for row in rows)):
        raise ValueError("native overall PASS contradicts component or risk findings")
    if "REVISE" in verdicts:
        raise NativeRevisionRequired(receipt)
    return receipt
